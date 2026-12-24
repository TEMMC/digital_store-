# MT Digital Store — central Google Drive account recovery

MT Digital Store uses **database0001mt@gmail.com** as the central Google Drive
storage owner. Users do not connect their own Drive accounts. The hosted Flask
backend authorizes this one central account using server-only OAuth credentials.

Each marketplace account is saved as a separate Fernet-encrypted file in the
central Drive account's private `appDataFolder`. The encrypted payload contains
the account's profile fields and its existing one-way password hash. The password
itself is never stored. On a fresh marketplace database, a user can enter their
registered email and password; the server downloads and decrypts that account's
backup, verifies the supplied password against the stored hash, and recreates the
account record. The hash is never returned to Android, WebView, or browser code.

The marketplace database remains the live source of truth for normal logins.
Google Drive is the encrypted recovery copy, not a replacement for the live
database or a substitute for regular database backups.

## 1. Configure the central Google account

1. Sign in to Google Cloud Console using the Google account
   `database0001mt@gmail.com`.
2. Create or select the MT Digital Store Google Cloud project.
3. Enable the **Google Drive API**.
4. Configure the OAuth consent screen for the app and add the central account as
   a test user if the consent screen is still in Testing.
5. Create an OAuth 2.0 client for a server-side web application. Add the exact
   redirect URI used by the OAuth flow/tool you use to obtain the refresh token.
6. Authorize `database0001mt@gmail.com` with the scope
   `https://www.googleapis.com/auth/drive.appdata`, requesting offline access,
   and obtain a refresh token.

The OAuth client ID identifies the MT Digital Store application. The client
secret and refresh token authorize the hosted backend to access the central
Drive account. These values belong only in the hosting provider's secret store;
never place them in the Android APK, repository, or chat.

## 2. Generate the encryption key

Generate a Fernet key on a trusted machine with Python and the cryptography package:

```sh
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Keep this key private and retain a secure offline copy. **Do not rotate or
regenerate it while backups exist**: old files cannot be decrypted without the
original key.

## 3. Configure the hosted backend

Deploy the `feature/android-google-drive-backup` branch using the repository's
`render.yaml` Blueprint, or merge it into the production branch first. The
service must use HTTPS and a persistent PostgreSQL database.

Set these environment variables in the hosting provider's private Environment /
Secrets settings:

- `GOOGLE_CLIENT_ID` — OAuth client ID for the server application.
- `GOOGLE_CLIENT_SECRET` — matching OAuth client secret.
- `GOOGLE_REFRESH_TOKEN` — refresh token authorized by
  `database0001mt@gmail.com`.
- `MT_CLOUD_ENCRYPTION_KEY` — the Fernet key generated above.
- `SECRET_KEY` — a long, random Flask session secret (generate through the
  hosting provider or a trusted secret generator).
- `MT_HTTPS=1`
- `MT_BIND_HOST=0.0.0.0`

The included Render Blueprint provisions the database and persistent upload disk.
Do not expose the secrets in build logs or public environment variables.

## 4. Point the Android APK at the hosted backend

In GitHub, open **TEMMC/digital_store- → Settings → Secrets and variables →
Actions → Variables**. Create a repository variable:

- Name: `MT_REMOTE_SERVER_URL`
- Value: the actual HTTPS origin of the deployed marketplace (no trailing path).

The Android build workflow reads this variable at build time. Rebuild the APK
after setting it. If it is blank, the app starts its on-device local marketplace;
that isolated local server cannot access the central Drive secrets and cannot
synchronize accounts across devices. For central account recovery, the Android
app must connect to the hosted backend.

## 5. What users experience

- New registrations are backed up automatically when central Drive is configured.
- Existing accounts are backed up after their next successful sign-in.
- Profile changes refresh an enabled backup.
- A fresh marketplace database can recover an account by email and password.
  The server validates the password hash before recreating the account.
- The signed-in app receives only safe profile fields. Its WebView local storage
  is private to the Android app; password hashes and session secrets are not sent.
- Users can disable backup from **Account → Google Drive backup**. Disabling it
  requests deletion of that account's Drive file.

## 6. Verify before production

1. Open `https://YOUR-HOST/health`; expect HTTP 200 and a connected database.
2. Register a test buyer account and confirm the backup page reports the central
   Drive connection as configured.
3. Sign in and confirm the account backup is uploaded.
4. On a staging copy with an empty marketplace database, attempt sign-in using
   the test account's email and password. Confirm the account is recreated and
   the user is signed in.
5. Confirm the Drive payload cannot be read without the Fernet key and that no
   password hash appears in API responses or browser storage.

Do not test account recovery by deleting production users. Use a staging database.

## Security notes

- Passwords are never backed up; only the one-way password hash is included
  inside the encrypted Drive payload.
- The Drive backup is encrypted before upload. Google Drive stores ciphertext.
- Never commit or paste `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`,
  `GOOGLE_REFRESH_TOKEN`, `MT_CLOUD_ENCRYPTION_KEY`, or `SECRET_KEY`.
- Back up the live marketplace database separately. Google Drive account files
  do not restore products, purchases, messages, reviews, or other marketplace
  tables.
- If the OAuth consent app remains in Testing mode, Google may expire refresh
  tokens. Complete the appropriate consent-screen publishing/verification
  steps for a stable production integration.
