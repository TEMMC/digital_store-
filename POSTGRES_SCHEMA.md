# MTDS PostgreSQL schema

This migration creates the initial relational schema used by the Flask application.

## Tables

- `user`, `product`, `news`, `notification`, and `download_log` preserve the current marketplace model.
- `mtds_google_drive_credentials` stores only encrypted refresh tokens for the three owner-controlled Drive roles.
- `message` is a temporary encrypted delivery-envelope queue. It has ciphertext and nonce fields only; it must never receive plaintext chat content. The intended queue lifecycle is deletion after acknowledgement or expiry (24 hours).
- `order` and `order_item` prepare durable order records using fixed-precision numeric amounts. Payment processing is not enabled by this schema.
- `product_review` stores one rating per user per product.

## Security

All tables have Row Level Security enabled. The `anon` and `authenticated` roles have no table privileges. The Flask backend is expected to connect directly using the private PostgreSQL `DATABASE_URL`; do not put a database password or privileged key in the mobile/web client.

The schema deliberately has no public RLS policies. If a future client feature needs the Supabase Data API, add narrowly scoped grants and ownership-based policies in a separate reviewed migration.

## Applying and verifying

The SQL in `migrations/0001_initial_mtds_postgres.sql` was applied to the empty Supabase project `digital-store`. Verification confirmed all ten tables exist, each has RLS enabled, and all tables have zero rows.

This is a fresh schema. It does not migrate any existing SQLite data. Before production cutover, check/export any existing Render SQLite records and import them deliberately. Do not point production at the new database until the Render `DATABASE_URL` is configured privately and the health endpoint confirms PostgreSQL.

## Important application follow-up

- The message model now accepts encrypted envelopes only. Client-side E2EE, local chat history, Drive backup/restore, and automated expiry cleanup still need implementation before messaging is production-ready.
- Orders and product reviews have schema/models only. No checkout, payment gateway, webhook verification, refunds, or seller settlement is implemented.
- Existing marketplace product/file storage integration remains separate from the relational schema.
