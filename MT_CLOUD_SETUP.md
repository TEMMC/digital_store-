# MT Cloud setup (central Google Drive account)

MT Cloud is the store's encrypted account-backup and recovery service. The
initial deployment uses the administrator-controlled account
`database0001mt@gmail.com`. Store users do not sign in to that account.

The ordinary store interface is branded MT Cloud. The Privacy Notice identifies
Google Drive as the underlying provider so users can make an informed choice.
Only users who opt in are included in cloud snapshots.

## Data and security model

- The live marketplace database remains the application's existing SQLAlchemy
  database. Google Drive is the central encrypted backup destination, not a
  transactional database.
- The backup is written to the Google Drive `appDataFolder`, not a public
  folder or shared link.
- The whole snapshot is encrypted and authenticated with Fernet before upload.
- The snapshot includes account profile fields, optional date of birth, account
  metadata, and the existing password hash. It never includes plaintext
  passwords.
- The Google refresh token and encryption key are server-only secrets.
- Do not put OAuth credentials, refresh tokens, encryption keys, or a token
  JSON file in Git, a browser, or an Android APK.

## 1. Prepare the central Google account

Sign in to Google Cloud Console as `database0001mt@gmail.com` and create a
project for the MT Digital Store integration. This project is required only
to enable the Drive API and issue OAuth credentials; it is not a separate
database or paid storage service.

1. Open https://console.cloud.google.com/
2. Create/select a project named **MT Digital Store Cloud**.
3. Enable the Google Drive API:
   https://console.cloud.google.com/apis/library/drive.googleapis.com
4. Configure Google Auth Platform / OAuth consent. Add the central account as
   a test user while configuring the application.
5. Create an OAuth client ID. Use the client ID and secret only on the server
   and in the one-time OAuth token setup process.

Google documentation:
- https://developers.google.com/drive/api/guides/about-sdk
- https://developers.google.com/drive/api/guides/appdata
- https://developers.google.com/identity/protocols/oauth2

## 2. Obtain a refresh token for the central account

Use Google's OAuth 2.0 Playground:
https://developers.google.com/oauthplayground/

1. Open the settings (gear icon).
2. Enable **Use your own OAuth credentials** and enter the OAuth client ID and
   client secret created for this project.
3. In Step 1, request this exact scope:
   `https://www.googleapis.com/auth/drive.appdata`
4. Authorize using `database0001mt@gmail.com`.
5. In Step 2, exchange the authorization code.
6. Copy the refresh token into the deployment platform's secret/environment
   settings. Do not commit it or send it in chat.

Use an OAuth consent configuration appropriate for production. A project left
in testing mode may have refresh-token lifetime restrictions.

## 3. Generate the encryption key

Run this on a trusted machine or in a private deployment shell:

```sh
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Save the generated key in the server's secret manager. Do not regenerate it
after backups exist: old backups cannot be decrypted with a new key.

## 4. Configure server secrets

Set these environment variables in the Flask hosting platform:

| Variable | Value |
|---|---|
| `GOOGLE_CLIENT_ID` | OAuth client ID |
| `GOOGLE_CLIENT_SECRET` | OAuth client secret |
| `GOOGLE_REFRESH_TOKEN` | Refresh token authorized by the central account |
| `MT_CLOUD_ENCRYPTION_KEY` | Fernet key generated above |
| `SECRET_KEY` | A separate long random Flask session secret |
| `SESSION_COOKIE_SECURE` | Set to `true` when the site is served over HTTPS |

Do not use a service-account key for a personal Gmail Drive. This integration
uses OAuth authorization by the central account.

## 5. Install and deploy

Install the dependencies from `requirements.txt`, then deploy the Flask app
with the existing production command (for example, `gunicorn app:app`).

The app performs a safe additive schema upgrade for the optional date-of-birth
and cloud-consent columns. Existing accounts are not automatically opted in.

## 6. Create the first backup

After the server secrets are configured, run:

```sh
flask --app app mt-cloud-backup
```

The command uploads one encrypted snapshot containing only users who opted in
to MT Cloud. New opted-in registrations and changes to cloud-backup consent
trigger an update. Schedule regular backups in the hosting platform; avoid
running full snapshots on every login.

## 7. Recovery

Preview which accounts are missing from the live database:

```sh
flask --app app mt-cloud-restore
```

Only after reviewing the preview, import missing accounts:

```sh
flask --app app mt-cloud-restore --apply
```

Recovery never overwrites an account that already exists by username or email.

## Important operational notes

- Google Drive is a file store. The live application continues to use its
  existing database for safe concurrent logins and registrations. Do not mount
  or edit the Drive backup as a live SQLite database.
- Configure regular scheduled `mt-cloud-backup` runs in the hosting platform
  for production. Registration/login retries are useful but are not a substitute
  for scheduled backups.
- Keep a second protected copy of the Fernet key. Losing it makes backups
  permanently unreadable.
- Test backup and recovery on a staging copy before relying on it for production.
- Users can opt out at registration. Build account settings and deletion
  workflows before promising self-service withdrawal or deletion.
