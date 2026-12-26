# API

FastAPI backend for orchestration, state tracking, and integrations.

## Run locally

1. Create a virtual environment.
2. Install the package with `pip install -e .`
3. Start the server with `uvicorn app.main:app --reload --host 0.0.0.0 --port 8000`

## Authentication

Authentication cannot be disabled. Accounts live in the `users` table; on an
empty database `GET /api/v1/setup/status` reports `needs_setup: true` and
`POST /api/v1/setup/admin` creates the first administrator (refused afterwards).
Login (`POST /api/v1/auth/token`) sets an `HttpOnly; Secure; SameSite=Lax`
session cookie; `GET /api/v1/auth/me` and `POST /api/v1/auth/logout` complete the flow.

Environment (bootstrap only):

```env
AUTH_SECRET_KEY=replace-with-random-secret   # openssl rand -hex 32
AUTH_COOKIE_SECURE=true                       # false only for plain-HTTP LAN access
DEV_SEED=false                                # demo data only when true
```

Operator settings (Proxmox, PBS, agents…) are stored in `app_settings`
(secrets encrypted) and managed through `/api/v1/setup/*` and `/api/v1/settings`.
A legacy `.env` with those keys (and `AUTH_USERNAME`/`AUTH_PASSWORD_HASH`) is
imported once on first start.

Alembic creates and changes every table (`app/db/migrations`, applied at startup). For a
new migration, run `alembic revision` from this directory.

Bcrypt passwords are limited to 72 bytes after UTF-8 encoding. The API pins `bcrypt<5` because `passlib==1.7.4` is not compatible with bcrypt 5.x.

To debug hash verification inside the API environment:

```powershell
py -c "from passlib.hash import bcrypt; print(bcrypt.verify('your-password', '$2b$12$paste_the_runtime_hash_here'))"
```

## Where to look

- `app/api/routes`: the HTTP routes; `app/services`: the work; `app/models`: the tables.
- `app/services/engines`: what differs with and without PBS.
- `app/services/host_agent.py`: the calls to the agent of the Proxmox host.

[CONTRIBUTING.md](../../CONTRIBUTING.md) says how to run it and test it,
[architecture.md](../../docs/architecture.md) how the parts work together.
