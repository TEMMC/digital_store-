import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from werkzeug.security import generate_password_hash, check_password_hash

_TEST_TMP = tempfile.TemporaryDirectory()
os.environ["DATABASE_URL"] = "sqlite:///" + str(Path(_TEST_TMP.name) / "drive-tests.db")
os.environ["UPLOAD_FOLDER"] = str(Path(_TEST_TMP.name) / "uploads")
os.environ["SECRET_KEY"] = "test-only-secret"

import app as marketplace
import mt_drive_backup as backup

backup.register(marketplace.app, marketplace.db, marketplace.User)


class CentralDriveRecoveryTests(unittest.TestCase):
    def setUp(self):
        marketplace.app.config.update(TESTING=True)
        with marketplace.app.app_context():
            marketplace.db.drop_all()
            marketplace.db.create_all()
        self.client = marketplace.app.test_client()

    def account_record(self, email="restore@example.test", role="buyer"):
        return {
            "schema": 3,
            "email_key": backup._email_key(email),
            "lookup_keys": [backup._lookup_key(email), backup._lookup_key("restored-user")],
            "password_hash": generate_password_hash("CorrectHorseBattery9"),
            "account": {
                "username": "restored-user",
                "email": email,
                "phone": "123",
                "role": role,
                "bio": "Recovered profile",
                "country": "Zimbabwe",
                "profile_image": None,
                "verified": 1,
                "created_at": "2026-01-01T00:00:00",
            },
        }

    def test_backup_payload_is_per_email_and_contains_only_hash(self):
        with marketplace.app.app_context():
            user = marketplace.User(
                username="payload-user", email="payload@example.test",
                password=generate_password_hash("NeverStorePlaintext123"),
                role="buyer",
            )
            marketplace.db.session.add(user)
            marketplace.db.session.commit()
            record = backup._user_record(user)
            self.assertEqual(record["email_key"], backup._email_key(user.email))
            self.assertNotIn("NeverStorePlaintext123", str(record))
            self.assertEqual(record["password_hash"], user.password)
            self.assertNotIn("id", record["account"])

    def test_restore_recreates_account_only_after_password_verification(self):
        record = self.account_record(role="admin")
        with marketplace.app.app_context(), patch.object(backup, "_configured", return_value=True), patch.object(
            backup, "_download", return_value=record
        ):
            restore = marketplace.app.extensions["mt_drive_login_restore"]
            self.assertIsNone(restore("restore@example.test", "wrong-password"))
            user = restore("restore@example.test", "CorrectHorseBattery9")
            self.assertIsNotNone(user)
            self.assertEqual(user.email, "restore@example.test")
            self.assertTrue(check_password_hash(user.password, "CorrectHorseBattery9"))
            self.assertEqual(user.role, "buyer")

    def test_restore_also_accepts_username_as_login_identifier(self):
        record = self.account_record()
        with marketplace.app.app_context(), patch.object(backup, "_configured", return_value=True), patch.object(
            backup, "_download", return_value=record
        ):
            restore = marketplace.app.extensions["mt_drive_login_restore"]
            user = restore("restored-user", "CorrectHorseBattery9")
            self.assertIsNotNone(user)
            self.assertEqual(user.username, "restored-user")
            self.assertEqual(user.email, "restore@example.test")

    def test_login_route_recovers_using_username(self):
        record = self.account_record()
        token_response = self.client.get("/login")
        import re
        token = re.search(rb'name="_csrf_token" value="([^"]+)"', token_response.data).group(1).decode()
        with patch.object(backup, "_configured", return_value=True), patch.object(
            backup, "_download", return_value=record
        ), patch.object(backup, "_upload"):
            response = self.client.post("/login", data={
                "_csrf_token": token,
                "username": "restored-user",
                "password": "CorrectHorseBattery9",
            }, follow_redirects=False)
        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as session:
            self.assertEqual(session.get("user"), "restored-user")

    def test_automatic_backup_is_enabled_for_new_account(self):
        with marketplace.app.app_context():
            user = marketplace.User(
                username="sync-user", email="sync@example.test",
                password=generate_password_hash("StrongPassword123"), role="buyer"
            )
            marketplace.db.session.add(user)
            marketplace.db.session.commit()
            sync = marketplace.app.extensions["mt_drive_backup_sync"]
            with patch.object(backup, "_configured", return_value=True), patch.object(
                backup, "_upload"
            ) as upload:
                self.assertTrue(sync(user))
                upload.assert_called_once_with(user)
            pref = marketplace.db.session.query(
                marketplace.db.metadata.tables["google_drive_backup_preferences"]
            ).first()
            self.assertIsNotNone(pref)
            self.assertTrue(pref.enabled)

    def test_restore_api_never_returns_password_hash(self):
        record = self.account_record()
        with marketplace.app.app_context():
            user = marketplace.User(
                username="api-user", email="api@example.test",
                password=generate_password_hash("StrongPassword123"), role="buyer"
            )
            marketplace.db.session.add(user)
            marketplace.db.session.commit()
            user_id = user.id
        with self.client.session_transaction() as session:
            session["user_id"] = user_id
        with patch.object(backup, "_configured", return_value=True), patch.object(
            backup, "_download", return_value=record
        ):
            response = self.client.get("/api/account/restore")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["status"], "ok")
        self.assertNotIn("password_hash", response.get_data(as_text=True))
        self.assertNotIn(record["password_hash"], response.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
