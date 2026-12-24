# Google Drive account backup — production activation

The existing MT Digital Store Android app connects to the hosted Flask marketplace when
the APK is built with `MT_REMOTE_SERVER_URL`. It does not contain Google OAuth credentials
or the encryption key. The hosted service stores each opted-in user's encrypted profile
backup in the private Google Drive `appDataFolder`.

## 1. Deploy the hosted backend

Deploy this repository's `feature/android-google-drive-backup` branch using the included
`render.yaml` Blueprint (or merge the feature branch into the production branch first).
The service health check is `/health`. Keep the service on HTTPS and use its actual
`https://…onrender.com` origin below.

Render will prompt for the four values marked `sync: false`. Add them under the web
service's Environment settings:

- `GOOGLE_CLIENT_ID`: OAuth 2.0 client ID from the Google Cloud project.
- `GOOGLE_CLIENT_SECRET`: matching OAuth client secret.
- `GOOGLE_REFRESH_TOKEN`: refresh token issued for `database0001mt@gmail.com`
  after granting the `https://www.googleapis.com/auth/drive.appdata` scope.
- `MT_CLOUD_ENCRYPTION_KEY`: a Fernet key generated once and retained securely.

The OAuth consent must be completed by the central Drive account. Enable the Google Drive
API in that same Google Cloud project. Do not use an access token in place of the refresh
token. If the OAuth app is in Testing mode, refresh tokens can expire; publish/verify the
consent configuration as appropriate for the account.

Generate the Fernet key on a trusted machine with Python and the cryptography package:

```sh
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Save the generated key in the Render secret value. Do not regenerate it after backups
exist: doing so makes existing encrypted backups unreadable. Back up the key securely.

## 2. Point Android builds at the hosted backend

In GitHub, open **TEMMC/digital_store- → Settings → Secrets and variables → Actions →
Variables → New repository variable**. Create:

- Name: `MT_REMOTE_SERVER_URL`
- Value: the hosted service's HTTPS origin, for example `https://your-real-service.onrender.com`
  (use the actual URL shown by the hosting provider; do not include a path).

The APK workflow reads this variable at build time. Re-run
**Build MT Digital Store APK** on `feature/android-google-drive-backup` after setting it.
The Android app then opens the hosted backend rather than its isolated on-device server,
so the same account database and Drive backup service are used across devices.

## 3. Verify live operation

1. Open `https://YOUR-HOST/health`; expect HTTP 200 and `{"status":"ok","database":"connected"}`.
2. Open `https://YOUR-HOST/account-backup`, sign in, enable backup, and save.
3. Confirm the page reports the server as configured and the save succeeds.
4. Sign in on a second device using the same hosted account. The authenticated restore
   endpoint is called automatically and the restored profile is stored in that app's
   WebView-private local storage.

The server encrypts profile data before upload. Passwords and password hashes are not
included in the Drive backup. Authentication remains on the hosted marketplace database;
the Drive backup restores profile data to the signed-in device, not a forgotten password.

## Security and operational notes

- Never commit these values, paste them into chat, or add them to Android/Gradle variables:
  `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REFRESH_TOKEN`,
  `MT_CLOUD_ENCRYPTION_KEY`, or `SECRET_KEY`.
- Use Render's secret environment settings for the four Drive values and its generated
  `SECRET_KEY` for Flask sessions.
- Keep the Render database persistent and backed up. Google Drive account backups are not
  a substitute for the marketplace database backup.
- Turning a user's backup off requests deletion of that user's Drive file.
