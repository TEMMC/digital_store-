"""MTDS central Google Drive OAuth administration.

Only the MTDS operator can start an authorization flow. Refresh tokens are
encrypted at rest with MT_CLOUD_ENCRYPTION_KEY and never returned by routes.
"""
from datetime import datetime
import hmac
import os
import secrets
from urllib.parse import urlencode

import requests
from cryptography.fernet import Fernet, InvalidToken
from flask import Blueprint, current_app, redirect, request, url_for
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import UniqueConstraint


GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
REDIRECT_URI_DEFAULT = "https://digital-store-5kvo.onrender.com/oauth/google/callback"

DRIVE_ROLES = {
    "account": {
        "email": "database0001mt@gmail.com",
        "scope": "https://www.googleapis.com/auth/drive.appdata",
        "label": "Account/profile storage",
    },
    "messaging": {
        "email": "database102mt@gmail.com",
        "scope": "https://www.googleapis.com/auth/drive.file",
        "label": "Chat backup and shared media storage",
    },
    "products": {
        "email": "database103mt@gmail.com",
        "scope": "https://www.googleapis.com/auth/drive.file",
        "label": "Product, image and address storage",
    },
}


def create_google_drive_blueprint(db):
    bp = Blueprint("mtds_google_drive_oauth", __name__)

    class GoogleDriveCredential(db.Model):
        __tablename__ = "mtds_google_drive_credentials"
        __table_args__ = (UniqueConstraint("role", name="uq_mtds_drive_role"),)

        id = db.Column(db.Integer, primary_key=True)
        role = db.Column(db.String(30), nullable=False, unique=True)
        google_email = db.Column(db.String(255), nullable=False)
        encrypted_refresh_token = db.Column(db.Text, nullable=False)
        updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow,
                               onupdate=datetime.utcnow)

    def get_fernet():
        key = os.getenv("MT_CLOUD_ENCRYPTION_KEY", "").strip()
        if not key:
            raise RuntimeError("MT_CLOUD_ENCRYPTION_KEY is not configured")
        try:
            return Fernet(key.encode("ascii"))
        except (ValueError, TypeError):
            raise RuntimeError("MT_CLOUD_ENCRYPTION_KEY must be a valid Fernet key")

    def serializer():
        secret = os.getenv("SECRET_KEY", "").strip()
        if not secret or secret == "change-this-secret-key":
            raise RuntimeError("Set a strong SECRET_KEY before enabling Google OAuth")
        return URLSafeTimedSerializer(secret, salt="mtds-central-drive-oauth-v1")

    def admin_authorized():
        expected = os.getenv("MTDS_OAUTH_SETUP_SECRET", "")
        supplied = request.form.get("setup_secret", "")
        return bool(expected and supplied and hmac.compare_digest(expected, supplied))

    @bp.route("/admin/google-drive/connect/<role>", methods=["GET", "POST"])
    def connect_google_drive(role):
        config = DRIVE_ROLES.get(role)
        if not config:
            return "Unknown storage role", 404

        if request.method == "GET":
            return (
                "<!doctype html><meta name='viewport' content='width=device-width,initial-scale=1'>"
                "<title>MTDS Drive authorization</title><h2>Authorize " + config["label"] + "</h2>"
                "<p>Google account required: <b>" + config["email"] + "</b></p>"
                "<form method='post'><label>MTDS setup secret "
                "<input type='password' name='setup_secret' required autocomplete='off'></label>"
                "<button type='submit'>Continue to Google</button></form>"
            )

        if not admin_authorized():
            return "Unauthorized", 401

        client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
        client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
        redirect_uri = os.getenv("GOOGLE_REDIRECT_URI", REDIRECT_URI_DEFAULT).strip()
        if not client_id or not client_secret:
            return "Google OAuth client credentials are not configured on the server", 503

        try:
            get_fernet()
            state = serializer().dumps({
                "role": role,
                "expected_email": config["email"],
                "nonce": secrets.token_urlsafe(24),
            })
        except RuntimeError as exc:
            return str(exc), 503

        scopes = "openid email " + config["scope"]
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": scopes,
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
        }
        return redirect(GOOGLE_AUTH_URL + "?" + urlencode(params), code=302)

    @bp.route("/oauth/google/callback", methods=["GET"])
    def google_drive_callback():
        error = request.args.get("error")
        if error:
            return "Google authorization was cancelled or denied. You can return to MTDS setup.", 400

        code = request.args.get("code", "")
        state = request.args.get("state", "")
        if not code or not state:
            return "Missing OAuth authorization code or state", 400

        try:
            payload = serializer().loads(state, max_age=600)
        except (BadSignature, SignatureExpired, RuntimeError):
            return "Invalid or expired OAuth state. Restart authorization from MTDS setup.", 400

        role = payload.get("role")
        config = DRIVE_ROLES.get(role)
        if not config or payload.get("expected_email") != config["email"]:
            return "Invalid storage authorization role", 400

        client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
        client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
        redirect_uri = os.getenv("GOOGLE_REDIRECT_URI", REDIRECT_URI_DEFAULT).strip()
        if not client_id or not client_secret:
            return "Google OAuth client credentials are not configured", 503

        try:
            token_response = requests.post(
                GOOGLE_TOKEN_URL,
                data={
                    "code": code,
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                },
                timeout=20,
            )
            token_response.raise_for_status()
            token_data = token_response.json()
            refresh_token = token_data.get("refresh_token")
            access_token = token_data.get("access_token")
            if not refresh_token or not access_token:
                return (
                    "Google did not return a refresh token. Restart authorization and "
                    "approve the requested access; ensure consent is requested.",
                    400,
                )

            profile_response = requests.get(
                GOOGLE_USERINFO_URL,
                headers={"Authorization": "Bearer " + access_token},
                timeout=20,
            )
            profile_response.raise_for_status()
            actual_email = profile_response.json().get("email", "").lower()
            if actual_email != config["email"].lower():
                return (
                    "Wrong Google account. This storage role requires "
                    + config["email"] + ". No token was saved.",
                    403,
                )

            encrypted = get_fernet().encrypt(refresh_token.encode("utf-8")).decode("ascii")
            record = GoogleDriveCredential.query.filter_by(role=role).first()
            if record is None:
                record = GoogleDriveCredential(
                    role=role,
                    google_email=actual_email,
                    encrypted_refresh_token=encrypted,
                )
                db.session.add(record)
            else:
                record.google_email = actual_email
                record.encrypted_refresh_token = encrypted
                record.updated_at = datetime.utcnow()
            db.session.commit()
            return (
                "<!doctype html><meta name='viewport' content='width=device-width,initial-scale=1'>"
                "<title>MTDS Drive connected</title><h2>Google Drive connected</h2>"
                "<p>Storage role: <b>" + config["label"] + "</b></p>"
                "<p>Authorized account: <b>" + actual_email + "</b></p>"
                "<p>The refresh token was encrypted before being stored. You can close this page.</p>"
            )
        except requests.RequestException:
            db.session.rollback()
            current_app.logger.exception("Google OAuth exchange failed for role %s", role)
            return "Google authorization exchange failed. Check server logs; token values are not logged.", 502
        except (RuntimeError, InvalidToken):
            db.session.rollback()
            current_app.logger.exception("MTDS credential encryption failed")
            return "Server encryption configuration is invalid. No credential was saved.", 503
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Could not save Google Drive credential for role %s", role)
            return "Could not save the Google Drive credential.", 500

    @bp.route("/admin/google-drive/status", methods=["GET", "POST"])
    def google_drive_status():
        if request.method == "POST":
            if not admin_authorized():
                return "Unauthorized", 401
            rows = GoogleDriveCredential.query.order_by(GoogleDriveCredential.role).all()
            status = {row.role: {"email": row.google_email, "connected": True}
                      for row in rows}
            return {"storage_roles": {
                role: {
                    "label": cfg["label"],
                    "expected_email": cfg["email"],
                    "connected": role in status,
                    "authorized_email": status.get(role, {}).get("email"),
                } for role, cfg in DRIVE_ROLES.items()
            }}
        return (
            "<!doctype html><meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>MTDS Drive status</title><h2>MTDS central Drive status</h2>"
            "<form method='post'><label>MTDS setup secret "
            "<input type='password' name='setup_secret' required autocomplete='off'></label>"
            "<button type='submit'>Check connections</button></form>"
        )

    return bp
