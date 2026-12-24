"""Encrypted per-account backup in the central Google Drive appDataFolder.

OAuth credentials and the encryption key are server-only environment variables.
No Google secrets are embedded in the Android APK.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from io import BytesIO

from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, session, url_for

bp = Blueprint("google_drive_backup", __name__)

BACKUP_PREFIX = "mt-digital-store-account-"
SCOPES = ["https://www.googleapis.com/auth/drive.appdata"]


def _configured():
    return all(os.environ.get(k) for k in (
        "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET",
        "GOOGLE_REFRESH_TOKEN", "MT_CLOUD_ENCRYPTION_KEY"
    ))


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
        refresh_token=os.environ["GOOGLE_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["GOOGLE_CLIENT_ID"],
        client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
        scopes=SCOPES,
    )
    credentials.refresh(Request())
    return build("drive", "v3", credentials=credentials, cache_discovery=False)


def _file_name(user_id):
    digest = hashlib.sha256(str(user_id).encode("utf-8")).hexdigest()
    return BACKUP_PREFIX + digest + ".enc"


def _user_record(user):
    # Keep all account data encrypted at rest; only safe profile fields are
    # ever returned to a signed-in client. Passwords are already hashes.
    values = {}
    for column in user.__table__.columns:
        name = column.name
        if name in {"username", "email", "phone", "role",
                    "bio", "country", "profile_image", "verified",
                    "date_of_birth", "created_at"}:
            value = getattr(user, name, None)
            if hasattr(value, "isoformat"):
                value = value.isoformat()
            values[name] = value
    return {"schema": 1, "user_id": user.id, "saved_at": datetime.now(timezone.utc).isoformat(),
            "account": values}


def _find_file(service, user_id):
    name = _file_name(user_id)
    result = service.files().list(
        spaces="appDataFolder",
        q="name = '{}' and trashed = false".format(name),
        pageSize=5, fields="files(id,name)"
    ).execute()
    return (result.get("files") or [None])[0]


def _upload(user):
    from googleapiclient.http import MediaIoBaseUpload
    service = _service()
    encrypted = _cipher().encrypt(json.dumps(
        _user_record(user), ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8"))
    media = MediaIoBaseUpload(BytesIO(encrypted), mimetype="application/octet-stream", resumable=False)
    existing = _find_file(service, user.id)
    if existing:
        service.files().update(fileId=existing["id"], media_body=media, fields="id").execute()
    else:
        service.files().create(
            body={"name": _file_name(user.id), "parents": ["appDataFolder"]},
            media_body=media, fields="id"
        ).execute()


def _download(user_id):
    from googleapiclient.http import MediaIoBaseDownload
    service = _service()
    existing = _find_file(service, user_id)
    if not existing:
        return None
    output = BytesIO()
    downloader = MediaIoBaseDownload(output, service.files().get_media(fileId=existing["id"]))
    done = False
    while not done:
        _, done = downloader.next_chunk()
    raw = _cipher().decrypt(output.getvalue())
    record = json.loads(raw.decode("utf-8"))
    if record.get("schema") != 1 or str(record.get("user_id")) != str(user_id):
        raise RuntimeError("Backup record validation failed")
    return record.get("account") or {}


def _delete(user_id):
    service = _service()
    existing = _find_file(service, user_id)
    if existing:
        service.files().delete(fileId=existing["id"]).execute()


def register(app, db, User):
    class BackupPreference(db.Model):
        __tablename__ = "google_drive_backup_preferences"
        id = db.Column(db.Integer, primary_key=True)
        user_id = db.Column(db.Integer, unique=True, nullable=False, index=True)
        enabled = db.Column(db.Boolean, nullable=False, default=False)
        updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    with app.app_context():
        db.create_all()

    def signed_in_user():
        username = session.get("user")
        if username:
            user = User.query.filter_by(username=username).first()
            if user is not None:
                return user
        user_id = session.get("user_id")
        return db.session.get(User, user_id) if user_id is not None else None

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
                if not _configured():
                    flash("Google Drive backup is enabled, but the server is not configured yet.")
                else:
                    try:
                        _upload(user)
                        flash("Your encrypted account backup was saved to Google Drive.")
                    except Exception as exc:
                        current_app.logger.warning("Google Drive backup failed: %s", type(exc).__name__)
                        flash("Backup could not be uploaded. Check the server configuration and try again.")
            else:
                if _configured():
                    try:
                        _delete(user.id)
                    except Exception as exc:
                        current_app.logger.warning("Google Drive backup deletion failed: %s", type(exc).__name__)
                        flash("Backup preference was turned off; deletion from Drive is pending.")
                    else:
                        flash("Google Drive account backup is off and its saved copy was deleted.")
                else:
                    flash("Google Drive account backup is off.")
            return redirect(url_for("google_drive_backup.account_backup_settings"))
        return render_template("account_backup.html",
            backup_enabled=bool(pref and pref.enabled),
            drive_configured=_configured())

    @bp.get("/api/account/restore")
    def restore_account():
        user = signed_in_user()
        if user is None:
            return jsonify({"status": "unauthorized"}), 401
        pref = BackupPreference.query.filter_by(user_id=user.id, enabled=True).first()
        if pref is None:
            return jsonify({"status": "not_enabled"}), 403
        if not _configured():
            return jsonify({"status": "temporarily_unavailable"}), 503
        try:
            account = _download(user.id)
        except Exception as exc:
            current_app.logger.warning("Google Drive restore failed: %s", type(exc).__name__)
            return jsonify({"status": "temporarily_unavailable"}), 503
        if not account:
            return jsonify({"status": "not_found"}), 404
        # Never expose password hashes, internal IDs or auth secrets to WebView.
        safe = {key: account.get(key) for key in (
            "username", "email", "phone", "role", "bio", "country",
            "profile_image", "verified", "date_of_birth", "created_at"
        )}
        return jsonify({"status": "ok", "account": safe,
                        "restored_at": datetime.now(timezone.utc).isoformat()})

    def backup_if_enabled(user):
        """Refresh an opted-in user's encrypted Drive backup after sign-in/profile edits."""
        if user is None or not _configured():
            return False
        pref = BackupPreference.query.filter_by(user_id=user.id, enabled=True).first()
        if pref is None:
            return False
        try:
            _upload(user)
            return True
        except Exception as exc:
            current_app.logger.warning("Google Drive automatic backup failed: %s", type(exc).__name__)
            return False

    app.extensions["mt_drive_backup_sync"] = backup_if_enabled
    app.register_blueprint(bp)
