"""Server-side Google Drive client for MTDS user content and media.

This client authenticates only as database102mt@gmail.com. Callers must encrypt
chat-history payloads before upload. Media uploads are private by default; the
application controls access through authenticated download routes.
"""
from __future__ import annotations

import os
import re
from io import BytesIO

CONTENT_SCOPES = ["https://www.googleapis.com/auth/drive.file"]


def configured() -> bool:
    return all((
        os.environ.get("GOOGLE_CLIENT_ID"),
        os.environ.get("GOOGLE_CLIENT_SECRET"),
        os.environ.get("MT_CONTENT_DRIVE_REFRESH_TOKEN"),
    ))


def service():
    """Return a Drive v3 client authenticated as the content-storage account."""
    if not configured():
        raise RuntimeError("MTDS content Google Drive OAuth is not configured")
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    credentials = Credentials(
        token=None,
        refresh_token=os.environ["MT_CONTENT_DRIVE_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["GOOGLE_CLIENT_ID"],
        client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
        scopes=CONTENT_SCOPES,
    )
    credentials.refresh(Request())
    return build("drive", "v3", credentials=credentials, cache_discovery=False)


def upload_blob(payload: bytes, *, owner_id: str, category: str,
                filename: str, mime_type: str = "application/octet-stream",
                encrypted: bool = False) -> str:
    """Upload private content; encrypted=True is mandatory for chat backups."""
    if not isinstance(payload, bytes) or not payload:
        raise ValueError("A non-empty bytes payload is required")
    if category == "chat-history" and not encrypted:
        raise ValueError("Chat-history backups must be encrypted before upload")
    if category not in {"chat-history", "poster", "image", "media"}:
        raise ValueError("Unsupported MTDS content category")
    from googleapiclient.http import MediaIoBaseUpload

    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", filename or "upload")[:120]
    # Opaque owner reference avoids placing usernames/emails in Drive filenames.
    import hashlib
    owner_ref = hashlib.sha256(str(owner_id).encode("utf-8")).hexdigest()[:24]
    name = "mtds-" + category + "-" + owner_ref + "-" + safe_name
    drive = service()
    media = MediaIoBaseUpload(BytesIO(payload), mimetype=mime_type, resumable=True)
    result = drive.files().create(
        body={"name": name, "description": "MTDS private " + category,
              "mimeType": mime_type},
        media_body=media,
        fields="id,name,mimeType",
    ).execute()
    return result["id"]


def download_blob(file_id: str) -> bytes:
    """Download a file by ID; callers must authorize ownership before calling."""
    from googleapiclient.http import MediaIoBaseDownload
    output = BytesIO()
    drive = service()
    request = drive.files().get_media(fileId=file_id)
    downloader = MediaIoBaseDownload(output, request)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    return output.getvalue()


def delete_blob(file_id: str) -> None:
    """Delete a Drive file after the application has verified its owner."""
    service().files().delete(fileId=file_id).execute()
