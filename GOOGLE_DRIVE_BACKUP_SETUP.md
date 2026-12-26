# MT Digital Store — dual Google Drive authorization

MTDS uses two separate central Google accounts. They have different refresh
tokens and different Drive scopes. The Google OAuth client ID and client secret
identify the same MTDS server application; they do not make the two accounts the
same identity.

| Google account | Purpose | OAuth scope | Render variable |
|---|---|---|---|
| database0001mt@gmail.com | Account recovery, login verifier and profile backup | `https://www.googleapis.com/auth/drive.appdata` | `MT_ACCOUNT_DRIVE_REFRESH_TOKEN` |
| database102mt@gmail.com | Chat-history backups, posters and shared media | `https://www.googleapis.com/auth/drive.file` | `MT_CONTENT_DRIVE_REFRESH_TOKEN` |

Users do not sign in to either central Google account. The hosted MTDS backend
uses the server-only OAuth credentials. Never put a Google password, OAuth
client secret or refresh token in the APK, source code, GitHub commits, or chat.

## 1. Create one Google OAuth client

1. Sign in to Google Cloud Console with the project owner account.
2. Enable the Google Drive API.
3. Configure the OAuth consent screen and add both central Google accounts as
   test users while the app is in Testing.
4. Create an OAuth 2.0 **Web application** client.
5. If using Google OAuth Playground to obtain the two refresh tokens, add this
   exact authorized redirect URI to the client:
   `https://developers.google.com/oauthplayground`
6. Keep the client ID and client secret private. The same client ID/secret pair
   is used to exchange both accounts' refresh tokens.

**Important publishing note:** If the OAuth consent screen is External and left in
Testing, Google expires authorizations and refresh tokens for non-basic Drive
scopes after seven days. Before relying on unattended backups, publish the
consent screen to Production and complete any Google verification that applies
to the requested Drive scopes. Do not treat a test-mode refresh token as a
permanent production credential. See Google's
[app audience guidance](https://support.google.com/cloud/answer/15549945) and
[OAuth token documentation](https://developers.google.com/identity/protocols/oauth2).

## 2. Authorize account storage

1. Open Google OAuth Playground in a browser.
2. Open its settings (gear) and enable **Use your own OAuth credentials**.
3. Enter the MTDS Web OAuth client ID and client secret.
4. Sign in to Google as **database0001mt@gmail.com**.
5. Request only the scope
   `https://www.googleapis.com/auth/drive.appdata`.
6. Authorize, exchange the authorization code for tokens, and copy the
   **refresh_token** value. Do not copy or share the access token.

## 3. Authorize content and media storage

Repeat the OAuth Playground process, but sign in as
**database102mt@gmail.com** and request this scope:

`https://www.googleapis.com/auth/drive.file`

Exchange the code and copy this account's **refresh_token** separately. Do not
reuse the first account's refresh token. This scope lets MTDS create and manage
files created by the application; it does not grant broad access to the entire
Drive account.

## 4. Generate the encryption key

Generate a Fernet key on a trusted machine:

```sh
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Keep an offline copy. Do not rotate it while encrypted account backups exist;
old backups cannot be decrypted without the original key.

## 5. Configure Render

Open the MTDS web service in Render → Environment. Add these variables as
**secret values**:

- `GOOGLE_CLIENT_ID` — OAuth Web client ID.
- `GOOGLE_CLIENT_SECRET` — matching OAuth Web client secret.
- `MT_ACCOUNT_DRIVE_REFRESH_TOKEN` — refresh token obtained while signed in as
  database0001mt@gmail.com.
- `MT_CONTENT_DRIVE_REFRESH_TOKEN` — refresh token obtained while signed in as
  database102mt@gmail.com.
- `MT_CLOUD_ENCRYPTION_KEY` — generated Fernet key.
- `SECRET_KEY` — long random Flask session secret (Render can generate this).
- `MT_HTTPS=1`
- `MT_BIND_HOST=0.0.0.0`

Save the changes and redeploy. Do not add any of these secrets as GitHub Actions
variables or Android build configuration. The Android app talks to the hosted
MTDS backend; it must not receive Drive credentials.

The old `GOOGLE_REFRESH_TOKEN` is supported only as a temporary migration
fallback for account backups. Once the new account token has been configured
and verified, remove the old variable from Render.

## 6. Current code boundaries

- `mt_drive_backup.py` uses the account-storage token and encrypts account
  recovery records before writing them to the first account's private
  `appDataFolder`.
- `mt_content_drive.py` uses the content-storage token and the narrower
  `drive.file` scope. It provides private file upload/download/delete helpers.
- Callers must encrypt chat-history backup bytes **before** calling
  `upload_blob(..., category="chat-history", encrypted=True)`. The helper
  rejects a chat-history upload that is not explicitly marked encrypted.
- The content Drive helper is not, by itself, a completed chat-history backup
  and restore workflow. The chat client still needs backup scheduling,
  per-account backup manifests, key recovery, and restore integration before
  reinstall recovery can be called complete.
- Poster/media access must be mediated by authenticated MTDS routes. Files are
  private by default; do not make a whole Drive folder public.

## 7. Verification checklist

1. Confirm both refresh tokens were obtained while signed in to their respective
   Google accounts.
2. Set both tokens in Render and redeploy.
3. Test the account backup with a staging user; confirm it lands in the first
   account's appDataFolder.
4. Upload a harmless test poster using the content helper; confirm it appears
   in the second account's Drive.
5. Confirm a chat-history upload is rejected unless the payload is encrypted.
6. Test account recovery and content restore against staging data before
   touching production records.

A successful OAuth token refresh proves authorization, not the full backup
workflow. Do not claim that chat history survives reinstall until encrypted
backup and restore have both been tested end to end.
