import os, re, tempfile, unittest
from pathlib import Path

_TMP = tempfile.TemporaryDirectory()
os.environ["DATABASE_URL"] = "sqlite:///" + str(Path(_TMP.name) / "test.db")
os.environ["UPLOAD_FOLDER"] = str(Path(_TMP.name) / "uploads")
os.environ["SECRET_KEY"] = "test-only-secret"

import app as marketplace
import mt_ephemeral_messaging as chat_extension
marketplace.app.config.update(TESTING=True)
chat_extension.register(marketplace.app, marketplace.db, marketplace.User,
                        marketplace.MTGroupMember, marketplace.DirectMessage,
                        marketplace.MTGroupMessage)

class MarketplaceSmokeTests(unittest.TestCase):
    def setUp(self):
        marketplace.app.config.update(TESTING=True)
        with marketplace.app.app_context():
            marketplace.db.drop_all()
            marketplace.db.create_all()
        self.client = marketplace.app.test_client()

    def token(self, page):
        response = self.client.get(page)
        self.assertEqual(response.status_code, 200, response.data[:500])
        match = re.search(rb'name="_csrf_token" value="([^"]+)"', response.data)
        self.assertIsNotNone(match, "CSRF token missing from form")
        return match.group(1).decode()

    def register_and_login(self, role="buyer", username="tester"):
        token = self.token("/register")
        response = self.client.post("/register", data={
            "_csrf_token": token, "username": username,
            "email": username + "@example.test", "password": "StrongPass123",
            "role": role
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        token = self.token("/login")
        response = self.client.post("/login", data={
            "_csrf_token": token, "username": username,
            "password": "StrongPass123"
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)

    def create_user(self, username):
        user = marketplace.User(username=username, email=username+"@example.test",
            password="test-hash", role="buyer")
        marketplace.db.session.add(user)
        marketplace.db.session.commit()
        return user

    def test_catalog_and_health(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/health").json["status"], "ok")
        self.assertEqual(self.client.get("/api/v1/status").json["status"], "online")

    def test_offline_study_centre(self):
        response = self.client.get("/study")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"ZIMSEC A-LEVEL", response.data)
        self.assertIn(b"mt-study.js", response.data)
        script = self.client.get("/static/mt-study.js")
        self.assertEqual(script.status_code, 200)
        for feature in (b"toggle-bookmark", b"topic-notes", b"quiz-exam",
                        b"study-daily-label", b"study-flashcard", b"renderMistakes",
                        b"study-mistakes"):
            self.assertIn(feature, script.data)
        self.assertEqual(self.client.get("/static/mt-study.css").status_code, 200)
        self.assertIn(b"study-bookmarks", response.data)
        self.assertIn(b"study-daily-card", response.data)

    def test_registration_role_is_limited_and_login(self):
        self.register_and_login(role="admin", username="publicuser")
        with self.client.session_transaction() as sess:
            self.assertEqual(sess["role"], "buyer")

    def test_seller_can_publish_and_edit(self):
        self.register_and_login(role="seller", username="creator")
        with marketplace.app.app_context():
            product = marketplace.Product(name="Demo Asset", description="A test product",
                price=0, is_free=1, category="Apps", seller="creator",
                file_path="https://example.test/demo.zip", approved=1)
            marketplace.db.session.add(product)
            marketplace.db.session.commit()
            product_id = product.id
        self.assertEqual(self.client.get("/dashboard").status_code, 200)
        self.assertEqual(self.client.get(f"/edit/{product_id}").status_code, 200)
        self.assertEqual(self.client.get(f"/product/{product_id}").status_code, 200)

    def test_favorites_and_reviews(self):
        self.register_and_login(username="buyer")
        with marketplace.app.app_context():
            product = marketplace.Product(name="Free Tool", category="Apps",
                seller="creator", file_path="https://example.test/tool.zip",
                is_free=1, approved=1)
            marketplace.db.session.add(product)
            marketplace.db.session.commit()
            product_id = product.id
        token = self.token(f"/product/{product_id}")
        self.assertEqual(self.client.post(f"/favorite/{product_id}",
            data={"_csrf_token": token}, follow_redirects=True).status_code, 200)
        self.assertEqual(self.client.get("/favorites").status_code, 200)
        token = self.token(f"/product/{product_id}")
        self.assertEqual(self.client.post(f"/review/{product_id}",
            data={"_csrf_token": token, "rating": "5", "comment": "Excellent"},
            follow_redirects=True).status_code, 200)
        with marketplace.app.app_context():
            saved = marketplace.db.session.get(marketplace.Product, product_id)
            self.assertEqual(saved.rating_count, 1)
            self.assertEqual(saved.rating, 5.0)

    def test_social_feed_and_about(self):
        self.assertEqual(self.client.get("/about").status_code, 200)
        self.register_and_login(username="poster")
        token = self.token("/feed")
        response = self.client.post("/feed", data={
            "_csrf_token": token, "body": "Hello MT community!"
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Hello MT community!", response.data)

    def test_direct_messages_and_call_requests(self):
        self.register_and_login(username="sender")
        with marketplace.app.app_context():
            other = self.create_user("receiver")
            other_id = other.id
        token = self.token(f"/messages/{other_id}")
        response = self.client.post(f"/messages/{other_id}", data={
            "_csrf_token": token, "body": "This plaintext must not be stored"
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        with marketplace.app.app_context():
            self.assertEqual(marketplace.DirectMessage.query.count(), 0)
        token = self.token(f"/messages/{other_id}")
        response = self.client.post(f"/call/{other_id}", data={
            "_csrf_token": token, "call_type": "video"
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        with marketplace.app.app_context():
            self.assertEqual(marketplace.CallRequest.query.count(), 1)

    def test_mt_group_membership_and_chat(self):
        self.register_and_login(username="groupuser")
        token = self.token("/mt-group")
        response = self.client.post("/mt-group", data={
            "_csrf_token": token, "action": "join"
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        token = self.token("/mt-group")
        response = self.client.post("/mt-group", data={
            "_csrf_token": token, "action": "send", "body": "No server chat history"
        }, follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        with marketplace.app.app_context():
            self.assertEqual(marketplace.MTGroupMessage.query.count(), 0)

    def test_encrypted_ephemeral_direct_message_queue(self):
        self.register_and_login(username="api_sender")
        with marketplace.app.app_context():
            receiver = marketplace.User(username="api_receiver",
                email="api_receiver@example.test",
                password=marketplace.generate_password_hash("StrongPass123"), role="buyer")
            marketplace.db.session.add(receiver)
            marketplace.db.session.commit()
            receiver_id = receiver.id
            sender_id = marketplace.User.query.filter_by(username="api_sender").first().id

        receiver_client = marketplace.app.test_client()
        receiver_login_page = receiver_client.get("/login")
        receiver_login_match = re.search(rb'name="_csrf_token" value="([^"]+)"', receiver_login_page.data)
        receiver_login_token = receiver_login_match.group(1).decode()
        receiver_client.post("/login", data={
            "_csrf_token": receiver_login_token,
            "username": "api_receiver", "password": "StrongPass123"
        }, follow_redirects=True)

        sender_device = "sender-device-test"
        receiver_device = "receiver-device-test"
        sender_pub = __import__("base64").b64encode(b"S" * 91).decode()
        receiver_pub = __import__("base64").b64encode(b"R" * 91).decode()
        self.client.put("/api/v2/chat/identity", json={
            "device_id": sender_device, "public_key": sender_pub
        })
        receiver_client.put("/api/v2/chat/identity", json={
            "device_id": receiver_device, "public_key": receiver_pub
        })

        message_id = "d2719f9a-2b31-4df7-a5d5-4d95f65a01a1"
        token = self.token(f"/messages/{receiver_id}")
        response = self.client.post("/api/v2/chat/send", json={
            "message_id": message_id,
            "conversation_id": f"direct:{min(sender_id, receiver_id)}:{max(sender_id, receiver_id)}",
            "kind": "direct",
            "recipient_id": receiver_id,
            "recipient_device_id": receiver_device,
            "sender_device_id": sender_device,
            "ciphertext": __import__("base64").b64encode(b"ciphertext-only").decode(),
            "iv": __import__("base64").b64encode(b"0123456789ab").decode()
        }, headers={"X-CSRF-Token": token})
        self.assertEqual(response.status_code, 202, response.data)

        inbox = receiver_client.get("/api/v2/chat/inbox?device_id=" + receiver_device)
        self.assertEqual(inbox.status_code, 200)
        self.assertEqual(len(inbox.json["messages"]), 1)
        self.assertNotIn("body", inbox.json["messages"][0])
        self.assertIn("ciphertext", inbox.json["messages"][0])

        receiver_page = receiver_client.get("/messages/" + str(sender_id))
        receiver_match = re.search(rb'name="_csrf_token" value="([^"]+)"', receiver_page.data)
        receiver_token = receiver_match.group(1).decode()
        ack = receiver_client.post("/api/v2/chat/ack", json={
            "device_id": receiver_device, "message_ids": [message_id]
        }, headers={"X-CSRF-Token": receiver_token})
        self.assertEqual(ack.status_code, 200)
        self.assertEqual(ack.json["removed"], 1)
        self.assertEqual(receiver_client.get(
            "/api/v2/chat/inbox?device_id=" + receiver_device).json["messages"], [])

    def test_legacy_plaintext_chat_api_is_disabled(self):
        self.register_and_login(username="legacyuser")
        token = self.token("/messages")
        response = self.client.post("/api/v1/messages/2", json={"body":"plaintext"},
                                    headers={"X-CSRF-Token": token})
        self.assertEqual(response.status_code, 410)
        response = self.client.get("/api/v1/mt-group")
        self.assertEqual(response.status_code, 410)

    def test_post_without_csrf_is_rejected(self):
        response = self.client.post("/login", data={"username": "x", "password": "y"})
        self.assertEqual(response.status_code, 400)

if __name__ == "__main__":
    unittest.main()
