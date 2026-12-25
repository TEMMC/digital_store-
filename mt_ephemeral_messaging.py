"""24-hour in-memory relay for client-encrypted MT Digital Store messages.

The relay stores only ciphertext envelopes in process memory. It does not write
message bodies or chat history to SQL, disk, or application logs. Public device
keys are stored in SQL so participants can establish P-256 ECDH sessions.
"""
from __future__ import annotations

import base64
import threading
import uuid
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import Blueprint, jsonify, request, session

TTL = timedelta(hours=24)
MAX_CIPHERTEXT_BYTES = 20 * 1024
MAX_QUEUE_PER_USER = 500
GROUP_NAME = "MT Group"
_QUEUE = {}
_QUEUE_LOCK = threading.RLock()
bp = Blueprint("mt_ephemeral_chat", __name__)


def _now():
    return datetime.now(timezone.utc)


def _iso(value):
    return value.isoformat().replace("+00:00", "Z")


def _decode_b64(value, maximum):
    if not isinstance(value, str) or not value or len(value) > maximum * 2:
        raise ValueError("invalid_binary_field")
    try:
        raw = base64.b64decode(value, validate=True)
    except Exception as exc:
        raise ValueError("invalid_binary_field") from exc
    if not raw or len(raw) > maximum:
        raise ValueError("invalid_binary_field")
    return raw


def _purge_locked(now=None):
    now = now or _now()
    for user_id in list(_QUEUE):
        _QUEUE[user_id] = [
            item for item in _QUEUE[user_id]
            if datetime.fromisoformat(item["expires_at"].replace("Z", "+00:00")) > now
        ]
        if not _QUEUE[user_id]:
            _QUEUE.pop(user_id, None)


def register(app, db, User, MTGroupMember, DirectMessage=None, MTGroupMessage=None):
    class ChatDeviceKey(db.Model):
        __tablename__ = "mt_chat_device_keys"
        id = db.Column(db.Integer, primary_key=True)
        user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
        device_id = db.Column(db.String(64), nullable=False)
        public_key = db.Column(db.String(2048), nullable=False)
        updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow,
                               onupdate=datetime.utcnow)
        __table_args__ = (db.UniqueConstraint("user_id", "device_id",
                                               name="uq_mt_chat_user_device"),)

    with app.app_context():
        db.create_all()
        # Delete legacy plaintext server-side chat rows during migration.
        if DirectMessage is not None:
            DirectMessage.query.delete(synchronize_session=False)
        if MTGroupMessage is not None:
            MTGroupMessage.query.delete(synchronize_session=False)
        db.session.commit()

    def authenticated_user():
        user_id = session.get("user_id")
        return db.session.get(User, user_id) if user_id else None

    def api_login_required(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            if authenticated_user() is None:
                return jsonify({"error": "authentication_required"}), 401
            return fn(*args, **kwargs)
        return wrapped

    @app.before_request
    def reject_legacy_plaintext_chat_apis():
        if request.path.startswith("/api/v1/messages/") or request.path == "/api/v1/mt-group":
            return jsonify({"error": "legacy_plaintext_chat_disabled",
                            "message": "Use encrypted MT Chat API v2."}), 410
        return None

    @bp.get("/api/v2/chat/identity")
    @api_login_required
    def get_identity():
        user = authenticated_user()
        device_id = request.args.get("device_id", "")[:64]
        if not device_id:
            return jsonify({"error": "device_id_required"}), 400
        record = ChatDeviceKey.query.filter_by(user_id=user.id, device_id=device_id).first()
        return jsonify({"user_id": user.id, "device_id": device_id,
                        "public_key": record.public_key if record else None})

    @bp.put("/api/v2/chat/identity")
    @api_login_required
    def put_identity():
        user = authenticated_user()
        data = request.get_json(silent=True) or {}
        device_id = str(data.get("device_id", ""))[:64]
        public_key = data.get("public_key")
        if not device_id:
            return jsonify({"error": "device_id_required"}), 400
        try:
            decoded = _decode_b64(public_key, 2048)
        except ValueError:
            return jsonify({"error": "invalid_public_key"}), 400
        if len(decoded) < 60 or len(decoded) > 256:
            return jsonify({"error": "unsupported_public_key"}), 400
        record = ChatDeviceKey.query.filter_by(user_id=user.id, device_id=device_id).first()
        if record is None:
            record = ChatDeviceKey(user_id=user.id, device_id=device_id, public_key=public_key)
            db.session.add(record)
        elif record.public_key != public_key:
            return jsonify({"error": "device_key_mismatch",
                            "message": "This device identity is already registered."}), 409
        db.session.commit()
        return jsonify({"status": "registered", "user_id": user.id,
                        "device_id": device_id})

    @bp.get("/api/v2/chat/keys/<int:target_user_id>")
    @api_login_required
    def get_public_keys(target_user_id):
        rows = ChatDeviceKey.query.filter_by(user_id=target_user_id).all()
        return jsonify({"user_id": target_user_id, "devices": [
            {"device_id": row.device_id, "public_key": row.public_key} for row in rows
        ]})

    @bp.get("/api/v2/chat/group/members")
    @api_login_required
    def group_members():
        user = authenticated_user()
        member = MTGroupMember.query.filter_by(user_id=user.id, group_name=GROUP_NAME).first()
        if member is None:
            return jsonify({"error": "membership_required"}), 403
        members = (db.session.query(User.id, User.username)
                   .join(MTGroupMember, MTGroupMember.user_id == User.id)
                   .filter(MTGroupMember.group_name == GROUP_NAME)
                   .order_by(User.username.asc()).all())
        result = []
        for member_user_id, username in members:
            keys = ChatDeviceKey.query.filter_by(user_id=member_user_id).all()
            result.append({"user_id": member_user_id, "username": username,
                           "devices": [{"device_id": key.device_id,
                                        "public_key": key.public_key} for key in keys]})
        return jsonify({"members": result})

    @bp.post("/api/v2/chat/send")
    @api_login_required
    def send_envelope():
        sender = authenticated_user()
        data = request.get_json(silent=True) or {}
        try:
            message_id = str(uuid.UUID(str(data.get("message_id", ""))))
            recipient_id = int(data.get("recipient_id"))
            ciphertext = _decode_b64(data.get("ciphertext"), MAX_CIPHERTEXT_BYTES)
            iv = _decode_b64(data.get("iv"), 12)
        except (ValueError, TypeError):
            return jsonify({"error": "invalid_message_envelope"}), 400
        if len(iv) != 12:
            return jsonify({"error": "invalid_iv"}), 400
        recipient_device_id = str(data.get("recipient_device_id", ""))[:64]
        sender_device_id = str(data.get("sender_device_id", ""))[:64]
        kind = data.get("kind", "direct")
        conversation_id = str(data.get("conversation_id", ""))[:100]
        if not recipient_device_id or not sender_device_id:
            return jsonify({"error": "device_id_required"}), 400
        if kind not in ("direct", "group") or not conversation_id:
            return jsonify({"error": "invalid_conversation"}), 400
        recipient = db.session.get(User, recipient_id)
        if recipient is None or recipient.id == sender.id:
            return jsonify({"error": "invalid_recipient"}), 400
        sender_key = ChatDeviceKey.query.filter_by(
            user_id=sender.id, device_id=sender_device_id).first()
        recipient_key = ChatDeviceKey.query.filter_by(
            user_id=recipient.id, device_id=recipient_device_id).first()
        if sender_key is None or recipient_key is None:
            return jsonify({"error": "chat_device_not_registered"}), 409
        if kind == "direct":
            expected = "direct:{}:{}".format(min(sender.id, recipient.id), max(sender.id, recipient.id))
            if conversation_id != expected:
                return jsonify({"error": "conversation_mismatch"}), 400
        else:
            if conversation_id != "group:" + GROUP_NAME:
                return jsonify({"error": "group_mismatch"}), 400
            sender_member = MTGroupMember.query.filter_by(
                user_id=sender.id, group_name=GROUP_NAME).first()
            recipient_member = MTGroupMember.query.filter_by(
                user_id=recipient.id, group_name=GROUP_NAME).first()
            if sender_member is None or recipient_member is None:
                return jsonify({"error": "membership_required"}), 403

        now = _now()
        envelope = {
            "message_id": message_id,
            "sender_id": sender.id,
            "sender_username": sender.username,
            "sender_device_id": sender_device_id,
            "sender_public_key": sender_key.public_key,
            "recipient_id": recipient.id,
            "recipient_device_id": recipient_device_id,
            "conversation_id": conversation_id,
            "kind": kind,
            "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
            "iv": base64.b64encode(iv).decode("ascii"),
            "created_at": _iso(now),
            "expires_at": _iso(now + TTL),
        }
        with _QUEUE_LOCK:
            _purge_locked(now)
            pending = _QUEUE.setdefault(recipient.id, [])
            if any(item["message_id"] == message_id and
                   item["recipient_device_id"] == recipient_device_id for item in pending):
                return jsonify({"status": "already_queued", "message_id": message_id}), 200
            if len(pending) >= MAX_QUEUE_PER_USER:
                return jsonify({"error": "recipient_queue_full"}), 429
            pending.append(envelope)
        return jsonify({"status": "queued", "message_id": message_id,
                        "expires_at": envelope["expires_at"]}), 202

    @bp.get("/api/v2/chat/inbox")
    @api_login_required
    def inbox():
        user = authenticated_user()
        device_id = request.args.get("device_id", "")[:64]
        if not device_id or ChatDeviceKey.query.filter_by(
                user_id=user.id, device_id=device_id).first() is None:
            return jsonify({"error": "unknown_device"}), 403
        with _QUEUE_LOCK:
            _purge_locked()
            messages = [item for item in _QUEUE.get(user.id, [])
                        if item["recipient_device_id"] == device_id][:100]
        return jsonify({"messages": messages, "ttl_hours": 24})

    @bp.post("/api/v2/chat/ack")
    @api_login_required
    def acknowledge():
        user = authenticated_user()
        data = request.get_json(silent=True) or {}
        device_id = str(data.get("device_id", ""))[:64]
        ids = data.get("message_ids")
        if not device_id or not isinstance(ids, list) or len(ids) > 100:
            return jsonify({"error": "invalid_acknowledgement"}), 400
        if ChatDeviceKey.query.filter_by(user_id=user.id, device_id=device_id).first() is None:
            return jsonify({"error": "unknown_device"}), 403
        wanted = {str(value) for value in ids if isinstance(value, str)}
        removed = 0
        with _QUEUE_LOCK:
            _purge_locked()
            pending = _QUEUE.get(user.id, [])
            kept = []
            for item in pending:
                if item["recipient_device_id"] == device_id and item["message_id"] in wanted:
                    removed += 1
                else:
                    kept.append(item)
            if kept:
                _QUEUE[user.id] = kept
            else:
                _QUEUE.pop(user.id, None)
        return jsonify({"status": "acknowledged", "removed": removed})

    @bp.get("/api/v2/chat/status")
    def chat_status():
        return jsonify({"status": "online", "relay": "ephemeral-memory",
                        "message_ttl_hours": 24, "chat_history_storage": "device-only",
                        "end_to_end_encryption": "p256-ecdh-aes-256-gcm",
                        "device_keys": "per-device"})

    app.register_blueprint(bp)
    app.extensions["mt_ephemeral_chat"] = {
        "ttl_seconds": int(TTL.total_seconds()),
        "queue_storage": "process-memory-only",
    }
