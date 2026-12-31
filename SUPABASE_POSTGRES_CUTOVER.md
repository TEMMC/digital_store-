# MTDS Supabase PostgreSQL cutover

## Required Render setting

Add `DATABASE_URL` to the `digital_store` Render web service environment.
Use the PostgreSQL URI shown by Supabase Dashboard → Project → Connect. Prefer
the Supabase Session Pooler URI when the direct database host is not reachable
from the Render network. Keep the URI private; never paste it into chat, issues,
commits, or logs. The application uses psycopg 3 and requires TLS for remote
PostgreSQL connections.

The application now fails closed on Render if `DATABASE_URL` is missing. It
will not silently create/use an ephemeral SQLite database in production.
SQLite remains the local-development fallback.

## What the application change does

- Normalizes Supabase `postgres://` and `postgresql://` URIs to
  `postgresql+psycopg://`.
- Enables SQLAlchemy connection health checks and connection recycling.
- Requires TLS for remote PostgreSQL when `sslmode` is not already specified.
- Removes the `/dbinfo` route, which exposed the complete database URI.
- Stops printing database credentials in application logs.
- Adds `/healthz`, which checks the active database with `SELECT 1` and
  returns only the database dialect and health state.
- Creates the current SQLAlchemy tables on first startup using the existing
  `db.create_all()` bootstrap.

## Data preservation warning

Changing `DATABASE_URL` does not copy records from the old SQLite database.
Before production cutover, export/import any existing user, product, news,
message, notification, download-log, and Google Drive credential rows if they
must be retained. Do not assume the Render filesystem copy is durable: the
current service is on Render Free and its SQLite file is ephemeral. The OAuth
credentials have not yet been authorized according to the known setup state,
so authorize the three Drive roles only after PostgreSQL is confirmed healthy.

## Verification

After adding `DATABASE_URL` and deploying:

1. Open `https://digital-store-5kvo.onrender.com/healthz`.
2. Expect HTTP 200 and JSON with `status: ok` and `database: postgresql`.
3. Check Render logs: they should report `Database dialect: postgresql`, not
   display the URI.
4. Only then continue with the three central Google Drive authorization flows.

## Central Drive account separation

- `database0001mt@gmail.com`: account, login/recovery, and profile data.
- `database102mt@gmail.com`: encrypted chat-history backups and shared media.
- `database103mt@gmail.com`: product records, images, and addresses.

The current OAuth module stores encrypted refresh tokens in the SQLAlchemy
database. It does not yet implement the actual Drive backup/restore workflows
for those data categories.
