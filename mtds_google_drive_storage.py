"""Role-isolated Google Drive file operations for MTDS.

OAuth refresh tokens remain encrypted in PostgreSQL. This module refreshes
short-lived access tokens on demand and never logs credentials or token values.
"""
import json
import os
import re

import requests
from cryptography.fernet import Fernet
from flask import current_app
from sqlalchemy import text

TOKEN_URL = "https://oauth2.googleapis.com/token"
DRIVE_API = "https://www.googleapis.com/drive/v3/files"
DRIVE_UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
ROLE_EMAILS = {
    "account": "database0001mt@gmail.com",
    "messaging": "database102mt@gmail.com",
    "products": "database103mt@gmail.com",
}


class DriveStorageError(RuntimeError):
    """A safe, user-facing Google Drive operation failure."""


class GoogleDriveStorage:
    def __init__(self, db):
        self.db = db

    def _access_token(self, role):
        if role not in ROLE_EMAILS:
            raise DriveStorageError("Unknown Google Drive storage role.")
        row = self.db.session.execute(
            text(
                "SELECT google_email, encrypted_refresh_token "
                "FROM public.mtds_google_drive_credentials WHERE role = :role"
            ),
            {"role": role},
        ).mappings().first()
        if not row or row["google_email"].lower() != ROLE_EMAILS[role]:
            raise DriveStorageError(
                "The assigned Google Drive account is not connected."
            )
        key = os.getenv("MT_CLOUD_ENCRYPTION_KEY", "").strip()
        client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
        client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
        if not key or not client_id or not client_secret:
            raise DriveStorageError("Google Drive server configuration is incomplete.")
        try:
            refresh_token = Fernet(key.encode("ascii")).decrypt(
                row["encrypted_refresh_token"].encode("ascii")
            ).decode("utf-8")
        except Exception as exc:
            raise DriveStorageError(
                "The saved Google Drive credential could not be decrypted."
            ) from exc
        try:
            response = requests.post(
                TOKEN_URL,
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                },
                timeout=25,
            )
            response.raise_for_status()
            token = response.json().get("access_token")
            if not token:
                raise DriveStorageError("Google did not return an access token.")
            return token
        except requests.RequestException as exc:
            current_app.logger.exception(
                "Google Drive access-token refresh failed for role %s", role
            )
            raise DriveStorageError(
                "Google Drive authorization needs attention. Reconnect this account."
            ) from exc

    def upload(self, role, file_storage, description=None):
        if role not in ROLE_EMAILS:
            raise DriveStorageError("Unknown Google Drive storage role.")
        if not file_storage or not file_storage.filename:
            raise DriveStorageError("Choose a file to upload.")
        token = self._access_token(role)
        metadata = {
            "name": file_storage.filename,
            "description": description or ("MTDS " + role + " storage"),
        }
        # Account/profile backups use Drive's private appDataFolder.
        if role == "account":
            metadata["parents"] = ["appDataFolder"]
        try:
            response = requests.post(
                DRIVE_UPLOAD,
                params={"uploadType": "multipart", "fields": "id,name,mimeType,size"},
                headers={"Authorization": "Bearer " + token},
                files={
                    "metadata": (
                        "metadata",
                        json.dumps(metadata),
                        "application/json; charset=UTF-8",
                    ),
                    "file": (
                        file_storage.filename,
                        file_storage.stream,
                        file_storage.mimetype or "application/octet-stream",
                    ),
                },
                timeout=(25, 900),
            )
            response.raise_for_status()
            result = response.json()
            if not result.get("id"):
                raise DriveStorageError("Google Drive did not return a file ID.")
            return result
        except requests.RequestException as exc:
            current_app.logger.exception(
                "Google Drive upload failed for role %s", role
            )
            raise DriveStorageError("Google Drive upload failed.") from exc

    def download_response(self, role, file_id):
        if role not in ROLE_EMAILS or not re.fullmatch(r"[A-Za-z0-9_-]{10,}", file_id or ""):
            raise DriveStorageError("Invalid Google Drive file reference.")
        token = self._access_token(role)
        try:
            response = requests.get(
                DRIVE_API + "/" + file_id,
                params={"alt": "media"},
                headers={"Authorization": "Bearer " + token},
                stream=True,
                timeout=(25, 180),
            )
            if response.status_code >= 400:
                response.close()
                raise DriveStorageError("Google Drive could not retrieve this file.")
            return response
        except requests.RequestException as exc:
            current_app.logger.exception(
                "Google Drive download failed for role %s", role
            )
            raise DriveStorageError("Google Drive download failed.") from exc

    def delete(self, role, file_id):
        if role not in ROLE_EMAILS or not re.fullmatch(r"[A-Za-z0-9_-]{10,}", file_id or ""):
            raise DriveStorageError("Invalid Google Drive file reference.")
        token = self._access_token(role)
        try:
            response = requests.delete(
                DRIVE_API + "/" + file_id,
                headers={"Authorization": "Bearer " + token},
                timeout=25,
            )
            if response.status_code not in (204, 404):
                response.raise_for_status()
        except requests.RequestException as exc:
            current_app.logger.exception(
                "Google Drive delete failed for role %s", role
            )
            raise DriveStorageError("Google Drive file deletion failed.") from exc
