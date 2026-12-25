# MT Digital Store — encrypted ephemeral messaging

## Storage and delivery contract

- The Android/WebView client generates a separate P-256 ECDH key pair for each device.
- The private key is non-exportable and stored in that device's app-private IndexedDB.
- The public device key is registered with the marketplace so other members can encrypt messages for that device.
- A conversation key is derived locally with ECDH + HKDF-SHA-256. Message bodies are encrypted with AES-256-GCM before the request is sent.
- Render receives ciphertext, IV, routing identifiers, public keys and timestamps. It never receives the message body in plaintext.
- The Render database holds only pending encrypted delivery envelopes. A recipient acknowledges an envelope after it has been decrypted and saved locally. Acknowledgement deletes the queue row.
- Every queue row expires after 24 hours. Expired rows are removed on API activity and by a cleanup worker that runs every five minutes.
- Chat history is stored in each device's IndexedDB. No server-side message history is maintained.
- Existing PostgreSQL DirectMessage and MTGroupMessage rows are purged during the hosted migration. Existing SQLite history on a phone is retained and imported into IndexedDB when the relevant conversation is opened.

## Render deployment

1. Deploy the repository's `render.yaml` Blueprint from the `feature/ephemeral-e2ee-messaging` branch.
2. Render provisions the marketplace web service and its PostgreSQL database. The database remains necessary for marketplace accounts, products, and public chat-device keys; chat bodies are not stored there.
3. Set the GitHub Actions repository variable `MT_REMOTE_SERVER_URL` to the actual HTTPS Render service URL.
4. Build the Android APK from this branch. A build with this variable blank runs the on-device local marketplace and cannot relay messages between phones.
5. Confirm `/api/v2/chat/status` reports `message_ttl_hours: 24` and `chat_history_storage: device-only`.

## Operational limitations

- The Android client polls every five seconds while the app is visible. There is no push notification service in this implementation. Messages wait in the encrypted queue while a recipient is offline, then expire after 24 hours.
- A Render/database outage or an unavailable internet connection delays delivery. A queue row is deleted after successful recipient acknowledgement or expiry.
- Public keys are distributed by the marketplace. The first version does not yet provide an out-of-band safety-number verification flow, so users should not treat the relay as resistant to a malicious server substituting public keys.
- The server can see sender/recipient IDs, device IDs, conversation routing IDs, timestamps and ciphertext sizes, but not plaintext message bodies.
- Device private keys and history are not backed up to Drive. Clearing app data or losing a phone can make that device's local history and private key unrecoverable. A new device creates its own key pair.
- Group delivery encrypts a separate envelope for every registered device of every other group member.
- The message queue is temporary ciphertext storage, not a permanent chat archive.

## Separate account backup

Google Drive account backup remains a separate feature using `database0001mt@gmail.com`. The messaging service does not use `database102mt@gmail.com` as a server or permanent archive. Drive OAuth credentials and encryption configuration still need to be completed before account backup can be activated.
