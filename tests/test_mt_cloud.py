import os
import unittest
from types import SimpleNamespace
from datetime import date

from cryptography.fernet import Fernet

os.environ["MT_CLOUD_ENCRYPTION_KEY"] = Fernet.generate_key().decode("ascii")

from unittest.mock import patch

from mt_cloud import (
    account_backup_for_user, build_backup_payload, decrypt_payload, encrypt_payload
)


class MTCloudCryptoTests(unittest.TestCase):
    def test_encrypted_backup_round_trip(self):
        payload = {
            "schema_version": 1,
            "service": "MT Cloud",
            "users": [{"username": "sample", "password_hash": "scrypt:hash"}],
        }
        encrypted = encrypt_payload(payload)
        self.assertNotIn(b"sample", encrypted)
        self.assertEqual(decrypt_payload(encrypted), payload)

    def test_backup_only_includes_consented_users(self):
        opted_in = SimpleNamespace(
            id=1, username="alice", email="alice@example.test", phone=None,
            password="scrypt:hash", role="buyer", bio=None, country=None,
            profile_image=None, verified=0, date_of_birth=date(2000, 1, 2),
            created_at=None, cloud_backup_consent=True,
        )
        opted_out = SimpleNamespace(
            id=2, username="bob", email="bob@example.test", phone=None,
            password="scrypt:hash", role="buyer", bio=None, country=None,
            profile_image=None, verified=0, date_of_birth=None,
            created_at=None, cloud_backup_consent=False,
        )
        payload = build_backup_payload([opted_in, opted_out])
        self.assertEqual([u["username"] for u in payload["users"]], ["alice"])
        self.assertEqual(payload["users"][0]["date_of_birth"], "2000-01-02")
        self.assertEqual(payload["users"][0]["password_hash"], "scrypt:hash")
        self.assertNotIn("password", payload["users"][0])


class AccountRestoreTests(unittest.TestCase):
    def test_restore_returns_only_matching_users_safe_profile(self):
        payload = {
            "users": [
                {
                    "id": 10, "username": "alice", "email": "alice@example.test",
                    "password_hash": "secret-hash", "cloud_backup_consent": True,
                    "role": "buyer",
                },
                {
                    "id": 11, "username": "bob", "email": "bob@example.test",
                    "password_hash": "other-hash", "cloud_backup_consent": True,
                    "role": "seller",
                },
            ]
        }
        with patch("mt_cloud.download_backup_from_drive", return_value=payload):
            record = account_backup_for_user(10)
        self.assertEqual(record["username"], "alice")
        self.assertNotIn("password_hash", record)
        self.assertNotIn("email", {"password_hash": record.get("password_hash")})
        self.assertIsNone(record.get("password_hash"))

    def test_restore_does_not_return_opted_out_user(self):
        payload = {
            "users": [{
                "id": 10, "username": "alice", "cloud_backup_consent": False
            }]
        }
        with patch("mt_cloud.download_backup_from_drive", return_value=payload):
            self.assertIsNone(account_backup_for_user(10))


if __name__ == "__main__":
    unittest.main()
