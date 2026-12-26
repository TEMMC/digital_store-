"""Encrypted account backup in the central MT Google Drive account.

The central Google account is authorized by server-only OAuth credentials. Each
marketplace account is stored as a separate Fernet-encrypted file in appDataFolder.
Password hashes are included only inside that encrypted server-side payload so an
account can be recovered on a fresh marketplace database; hashes are never returned
to Android/WebView clients.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from io import BytesIO

from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

bp = Blueprint("google_drive_backup", __name__)
BACKUP_PREFIX = "mt-digital-store-account-"
SCOPES = ["https://www.googleapis.com/auth/drive.appdata"]
ACCOUNT_FIELDS = (
    "username", "email", "phone", "role", "bio", "country",
    "profile_image", "verified", "created_at",
)


def _account_refresh_token():
    # Legacy GOOGLE_REFRESH_TOKEN remains a migration fallback only.
    return os.environ.get("MT_ACCOUNT_DRIVE_REFRESH_TOKEN") or os.environ.get("GOOGLE_REFRESH_TOKEN")


def _configured():
    return all((os.environ.get("GOOGLE_CLIENT_ID"),
                os.environ.get("GOOGLE_CLIENT_SECRET"),
                _account_refresh_token(),
                os.environ.get("MT_CLOUD_ENCRYPTION_KEY")))


def _cipher():
    from cryptography.fernet import Fernet
    key = os.environ.get("MT_CLOUD_ENCRYPTION_KEY", "")
    if not key:
        raise RuntimeError("Google Drive backup encryption is not configured")
    return Fernet(key.encode("ascii"))


def _service():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    credentials = Credentials(
        token=None,
        refresh_token=_account_refresh_token(),
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["GOOGLE_CLIENT_ID"],
        client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
        scopes=SCOPES,
    )
    credentials.refresh(Request())
    return build("drive", "v3", credentials=credentials, cache_discovery=False)


def _email_key(email):
    normalized = (email or "").strip().lower()
    if not normalized or len(normalized) > 200 or not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", normalized):
        raise ValueError("A valid account email is required")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _lookup_key(identifier):
    normalized = (identifier or "").strip().lower()
    if not normalized or len(normalized) > 200:
        raise ValueError("A valid account identifier is required")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _file_name(identifier):
    return BACKUP_PREFIX + _lookup_key(identifier) + ".enc"


def _user_record(user):
    account = {}
    for name in ACCOUNT_FIELDS:
        value = getattr(user, name, None)
        if hasattr(value, "isoformat"):
            value = value.isoformat()
        account[name] = value
    return {
        "schema": 3,
        "email_key": _email_key(user.email),
        "lookup_keys": [_lookup_key(user.email), _lookup_key(user.username)],
        "saved_at": datetime.now(timezone.utc).isoformat(),
        "account": account,
        # This is a one-way password hash, encrypted before it ever reaches Drive.
        "password_hash": user.password,
    }


def _find_file(service, identifier):
    name = _file_name(identifier)
    result = service.files().list(
        spaces="appDataFolder",
        q="name = '{}' and trashed = false".format(name),
        pageSize=5, fields="files(id,name)"
    ).execute()
    return (result.get("files") or [None])[0]


def _upload(user):
    from googleapiclient.http import MediaIoBaseUpload
    service = _service()
    payload = json.dumps(
        _user_record(user), ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    encrypted = _cipher().encrypt(payload)
    media = MediaIoBaseUpload(BytesIO(encrypted), mimetype="application/octet-stream", resumable=False)
    # Both email and username are valid login identifiers, so keep an
    # independently addressable encrypted lookup file for each one.
    for identifier in {user.email.strip().lower(), user.username.strip().lower()}:
        existing = _find_file(service, identifier)
        media = MediaIoBaseUpload(BytesIO(encrypted), mimetype="application/octet-stream", resumable=False)
        if existing:
            service.files().update(fileId=existing["id"], media_body=media, fields="id").execute()
        else:
            service.files().create(
                body={"name": _file_name(identifier), "parents": ["appDataFolder"]},
                media_body=media, fields="id"
            ).execute()


def _download(identifier):
    from googleapiclient.http import MediaIoBaseDownload
    service = _service()
    existing = _find_file(service, identifier)
    if not existing:
        return None
    output = BytesIO()
    downloader = MediaIoBaseDownload(output, service.files().get_media(fileId=existing["id"]))
    done = False
    while not done:
        _, done = downloader.next_chunk()
    record = json.loads(_cipher().decrypt(output.getvalue()).decode("utf-8"))
    account = record.get("account") or {}
    lookup_keys = record.get("lookup_keys") or []
    if record.get("schema") != 3 or _lookup_key(identifier) not in lookup_keys:
        raise RuntimeError("Backup record validation failed")
    normalized = identifier.strip().lower()
    if normalized not in {
        (account.get("email") or "").strip().lower(),
        (account.get("username") or "").strip().lower(),
    }:
        raise RuntimeError("Backup account identity mismatch")
    if record.get("email_key") != _email_key(account.get("email")):
        raise RuntimeError("Backup email validation failed")
    if not record.get("password_hash"):
        raise RuntimeError("Backup is missing its password verifier")
    return record


def _delete(identifier):
    service = _service()
    existing = _find_file(service, identifier)
    if existing:
        service.files().delete(fileId=existing["id"]).execute()


def register(app, db, User):
    class BackupPreference(db.Model):
        __tablename__ = "google_drive_backup_preferences"
        id = db.Column(db.Integer, primary_key=True)
        user_id = db.Column(db.Integer, unique=True, nullable=False, index=True)
        enabled = db.Column(db.Boolean, nullable=False, default=True)
        updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    with app.app_context():
        db.create_all()

    def signed_in_user():
        uid = session.get("user_id")
        if uid is not None:
            return db.session.get(User, uid)
        username = session.get("user")
        return User.query.filter_by(username=username).first() if username else None

    def backup_if_enabled(user, create_preference=True):
        if user is None or not _configured():
            return False
        pref = BackupPreference.query.filter_by(user_id=user.id).first()
        if pref is None and create_preference:
            pref = BackupPreference(user_id=user.id, enabled=True)
            db.session.add(pref)
            db.session.commit()
        if pref is None or not pref.enabled:
            return False
        try:
            _upload(user)
            return True
        except Exception as exc:
            current_app.logger.warning("Google Drive account backup failed: %s", type(exc).__name__)
            return False

    def restore_login_account(email, password):
        """Recover a missing local account only after the supplied password verifies."""
        if not _configured() or not email or not password:
            return None
        try:
            record = _download(email.strip().lower())
            if not record or not check_password_hash(record["password_hash"], password):
                return None
            account = record["account"]
            # Never permit a Drive restore to create or overwrite an administrator.
            role = account.get("role") if account.get("role") in ("buyer", "seller") else "buyer"
            created = account.get("created_at")
            try:
                created_at = datetime.fromisoformat(created) if created else datetime.utcnow()
            except (TypeError, ValueError):
                created_at = datetime.utcnow()
            user = User(
                username=account["username"],
                email=account["email"].strip().lower(),
                phone=account.get("phone"),
                password=record["password_hash"],
                role=role,
                bio=account.get("bio"),
                country=account.get("country"),
                profile_image=account.get("profile_image"),
                verified=0,
                created_at=created_at,
            )
            db.session.add(user)
            db.session.commit()
            return user
        except Exception as exc:
            db.session.rollback()
            current_app.logger.warning("Google Drive account restore failed: %s", type(exc).__name__)
            return None

    @bp.route("/account-backup", methods=["GET", "POST"])
    def account_backup_settings():
        user = signed_in_user()
        if user is None:
            return redirect(url_for("login"))
        pref = BackupPreference.query.filter_by(user_id=user.id).first()
        if request.method == "POST":
            enabled = request.form.get("enabled") == "on"
            if pref is None:
                pref = BackupPreference(user_id=user.id, enabled=enabled)
                db.session.add(pref)
            else:
                pref.enabled = enabled
                pref.updated_at = datetime.utcnow()
            db.session.commit()
            if enabled:
                if backup_if_enabled(user):
                    flash("Encrypted account backup saved to the central MT Google Drive.")
                else:
                    flash("Backup is enabled, but upload failed. Check central Google Drive server authorization.")
            else:
                try:
                    if _configured():
                        _delete(user.email)
                        if user.username.strip().lower() != user.email.strip().lower():
                            _delete(user.username)
                    flash("Google Drive backup disabled and its saved copy deleted.")
                except Exception as exc:
                    current_app.logger.warning("Google Drive backup deletion failed: %s", type(exc).__name__)
                    flash("Backup is disabled. The saved Drive copy could not be deleted yet.")
            return redirect(url_for("google_drive_backup.account_backup_settings"))
        return render_template(
            "account_backup.html",
            backup_enabled=bool(pref.enabled if pref else True),
            drive_configured=_configured(),
        )

    @bp.get("/api/account/restore")
    def restore_account():
        user = signed_in_user()
        if user is None:
            return jsonify({"status": "unauthorized"}), 401
        try:
            pref = BackupPreference.query.filter_by(user_id=user.id).first()
            if pref is not None and not pref.enabled:
                return jsonify({"status": "not_enabled"}), 403
            record = _download(user.email) if _configured() else None
            account = (record or {}).get("account") or {}
            if not account:
                return jsonify({"status": "not_found"}), 404
            safe = {key: account.get(key) for key in ACCOUNT_FIELDS}
            return jsonify({
                "status": "ok",
                "account": safe,
                "restored_at": datetime.now(timezone.utc).isoformat(),
            })
        except Exception as exc:
            current_app.logger.warning("Google Drive profile restore failed: %s", type(exc).__name__)
            return jsonify({"status": "temporarily_unavailable"}), 503

    app.extensions["mt_drive_backup_sync"] = backup_if_enabled
    app.extensions["mt_drive_login_restore"] = restore_login_account
    app.register_blueprint(bp)
