# MTDS central Google Drive OAuth setup

The backend exposes a server-side OAuth callback for the three owner-controlled
Google Drive accounts. Normal MTDS users do not authorize these accounts.

## Render environment variables

Configure these values in the Render service environment:

- `GOOGLE_CLIENT_ID`: OAuth web client ID from Google Cloud.
- `GOOGLE_CLIENT_SECRET`: OAuth web client secret. Keep it server-side.
- `GOOGLE_REDIRECT_URI`: `https://digital-store-5kvo.onrender.com/oauth/google/callback`
- `SECRET_KEY`: a long, random Flask signing secret (replace the insecure default).
- `MTDS_OAUTH_SETUP_SECRET`: a separate long, random secret used only to open the owner authorization flow.
- `MT_CLOUD_ENCRYPTION_KEY`: a Fernet key used to encrypt refresh tokens at rest.

Generate a Fernet key in a trusted Python environment with:

```sh
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Do not commit or share any of these values. If a key is lost, credentials
encrypted with it cannot be decrypted; keep a secure owner-only backup.

## Google OAuth client

Create one **Web application** OAuth client. Add this exact authorized redirect
URI (no trailing slash):

```
https://digital-store-5kvo.onrender.com/oauth/google/callback
```

No JavaScript origin is needed for this server-side authorization-code flow.
The OAuth consent screen must include the three central accounts as test users
while the app is in Testing mode.

## Authorize each central account

After deploying this branch and configuring the Render environment variables,
open each route while signed into the MTDS server in a browser:

- `/admin/google-drive/connect/account` — authorize `database0001mt@gmail.com`
- `/admin/google-drive/connect/messaging` — authorize `database102mt@gmail.com`
- `/admin/google-drive/connect/products` — authorize `database103mt@gmail.com`

Enter the `MTDS_OAUTH_SETUP_SECRET` in the form. Google must show the matching
central account. If the wrong Google account is selected, cancel and restart
with the correct account. The backend checks the returned account email before
saving anything.

The account role requests the Drive `drive.appdata` scope. Messaging and
product roles request `drive.file`. Google may require consent again if a
refresh token is revoked or expires.

Check connection status at `/admin/google-drive/status` and submit the same
setup secret. The status response contains account addresses and connection
state only; it never returns refresh tokens.

## Security and current scope

- OAuth state is signed and expires after 10 minutes.
- Refresh tokens are encrypted with Fernet before database storage.
- Tokens are not included in URLs, HTML responses, or application logs.
- Do not expose the setup secret or OAuth client secret to ordinary users.
- This change establishes authorization and encrypted credential storage. It
  does not yet migrate product files, user profiles, or chat backups to Drive;
  those storage integrations must use the matching role explicitly.
