# Google Drive account backup configuration

The Android application remains the existing MT Digital Store app. This feature adds optional encrypted account backup to the existing Flask marketplace backend.

Configure these variables on the **server only** (never in the APK or Git repository):

- `GOOGLE_CLIENT_ID`
- `GOOGLE_CLIENT_SECRET`
- `GOOGLE_REFRESH_TOKEN` — OAuth refresh token authorized for `database0001mt@gmail.com` with the Drive `drive.appdata` scope
- `MT_CLOUD_ENCRYPTION_KEY` — Fernet key generated with Python
- `SECRET_KEY` — stable, random Flask session key

Install server dependencies from `requirements.txt`. Deploy the backend over HTTPS and set the GitHub Actions repository variable `MT_REMOTE_SERVER_URL` to its HTTPS origin before building the APK. Do not put central Drive credentials or the encryption key in Android app configuration.

Each opted-in account is stored as its own authenticated-encrypted file in Google Drive's private `appDataFolder`. The WebView restore endpoint only returns non-secret profile fields for the currently signed-in account. Password hashes remain encrypted in the backup and are never returned to the client. Turning backup off requests deletion of that account's Drive file.
