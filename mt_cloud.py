"""MT Cloud encrypted central backup storage.

The provider is Google Drive's application-data area. Only the backend uses
Google OAuth credentials; never put refresh tokens or encryption keys in a
browser, mobile client, source file, or repository.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from io import BytesIO
from typing import Iterable

from cryptography.fernet import Fernet, InvalidToken

BACKUP_FILENAME = "mt-digital-store-accounts-v1.enc"
SCOPES = ["https://www.googleapis.com/auth/drive.appdata"]


class MTCloudError(RuntimeError):
    """Base exception for MT Cloud operations."""


class MTCloudNotConfigured(MTCloudError):
    """Raised when the central Drive connection is not configured."""


def is_configured() -> bool:
    return all(
        os.environ.get(name)
        for name in (
            "GOOGLE_CLIENT_ID",
            "GOOGLE_CLIENT_SECRET",
            "GOOGLE_REFRESH_TOKEN",
            "MT_CLOUD_ENCRYPTION_KEY",
        )
    )


def _fernet() -> Fernet:
    key = os.environ.get("MT_CLOUD_ENCRYPTION_KEY", "")
    if not key:
        raise MTCloudNotConfigured("MT_CLOUD_ENCRYPTION_KEY is not configured")
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise MTCloudNotConfigured(
            "MT_CLOUD_ENCRYPTION_KEY must be a valid Fernet key"
        ) from exc


def encrypt_payload(payload: dict) -> bytes:
    """Serialize and authenticate-encrypt a backup in memory."""
    raw = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    return _fernet().encrypt(raw)


def decrypt_payload(ciphertext: bytes) -> dict:
    """Decrypt and validate an MT Cloud backup."""
    try:
        decoded = _fernet().decrypt(ciphertext)
        payload = json.loads(decoded.decode("utf-8"))
    except (InvalidToken, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MTCloudError("Backup could not be authenticated or decoded") from exc
    if payload.get("schema_version") != 1 or not isinstance(
        payload.get("users"), list
    ):
        raise MTCloudError("Unsupported or invalid MT Cloud backup format")
    return payload


def _user_record(user) -> dict:
    # Store the existing password hash only; never serialize a plaintext password.
    dob = getattr(user, "date_of_birth", None)
    created = getattr(user, "created_at", None)
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "phone": user.phone,
        "password_hash": user.password,
        "role": user.role,
        "bio": user.bio,
        "country": user.country,
        "profile_image": user.profile_image,
        "verified": user.verified,
        "date_of_birth": dob.isoformat() if dob else None,
        "created_at": created.isoformat() if created else None,
        "cloud_backup_consent": bool(
            getattr(user, "cloud_backup_consent", False)
        ),
    }


def build_backup_payload(users: Iterable) -> dict:
    consented = [
        _user_record(user)
        for user in users
        if bool(getattr(user, "cloud_backup_consent", False))
    ]
    return {
        "schema_version": 1,
        "service": "MT Cloud",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "users": consented,
    }


def _drive_service():
    if not is_configured():
        raise MTCloudNotConfigured(
            "Set GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, "
            "GOOGLE_REFRESH_TOKEN and MT_CLOUD_ENCRYPTION_KEY"
        )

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


def backup_users_to_drive(users: Iterable) -> dict:
    """Upload one encrypted snapshot into the account's private appDataFolder."""
    if not is_configured():
        return {"status": "not_configured", "users_backed_up": 0}

    from googleapiclient.http import MediaIoBaseUpload

    payload = build_backup_payload(users)
    encrypted = encrypt_payload(payload)
    service = _drive_service()
    matches = (
        service.files()
        .list(
            spaces="appDataFolder",
            q="name = '{}' and trashed = false".format(BACKUP_FILENAME),
            pageSize=10,
            fields="files(id,name,modifiedTime)",
        )
        .execute()
        .get("files", [])
    )
    media = MediaIoBaseUpload(
        BytesIO(encrypted),
        mimetype="application/octet-stream",
        resumable=False,
    )
    if matches:
        file_id = matches[0]["id"]
        result = (
            service.files()
            .update(
                fileId=file_id,
                media_body=media,
                fields="id,name,modifiedTime",
            )
            .execute()
        )
    else:
        result = (
            service.files()
            .create(
                body={"name": BACKUP_FILENAME, "parents": ["appDataFolder"]},
                media_body=media,
                fields="id,name,modifiedTime",
            )
            .execute()
        )
    return {
        "status": "ok",
        "file_id": result.get("id"),
        "modified_time": result.get("modifiedTime"),
        "users_backed_up": len(payload["users"]),
    }


def download_backup_from_drive() -> dict:
    """Download and decrypt the central encrypted snapshot for recovery."""
    if not is_configured():
        raise MTCloudNotConfigured("MT Cloud is not configured")

    from googleapiclient.http import MediaIoBaseDownload

    service = _drive_service()
    matches = (
        service.files()
        .list(
            spaces="appDataFolder",
            q="name = '{}' and trashed = false".format(BACKUP_FILENAME),
            pageSize=10,
            fields="files(id,name)",
        )
        .execute()
        .get("files", [])
    )
    if not matches:
        raise MTCloudError("No MT Cloud backup exists in the central account")

    request = service.files().get_media(fileId=matches[0]["id"])
    output = BytesIO()
    downloader = MediaIoBaseDownload(output, request)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    return decrypt_payload(output.getvalue())

def account_backup_for_user(user_id: int) -> dict | None:
    """Return one opted-in account record from Drive, never the full snapshot."""
    payload = download_backup_from_drive()
    for record in payload.get("users", []):
        if record.get("id") == user_id and record.get("cloud_backup_consent"):
            # Never send password hashes or internal backup metadata to a client.
            return {
                "username": record.get("username"),
                "email": record.get("email"),
                "phone": record.get("phone"),
                "role": record.get("role"),
                "bio": record.get("bio"),
                "country": record.get("country"),
                "profile_image": record.get("profile_image"),
                "verified": bool(record.get("verified", 0)),
                "date_of_birth": record.get("date_of_birth"),
                "created_at": record.get("created_at"),
            }
    return None
