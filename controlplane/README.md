# Tomato control plane

## 1. Configure the API

The React app uses the existing FastAPI service and PostgreSQL database. Set TOMATO_ADMIN_USERNAME (default admin) and a strong TOMATO_ADMIN_PASSWORD in dataplane/.env. Use ASCII credentials. An empty password disables admin access. Configure the database, Redis and model providers as described in dataplane/.env.example.

Optional GROK_RPM and LUNA_RPM are positive integer deployment estimates. Only initialized clients count. If an initialized model lacks RPM, the estimate is unavailable. Assignment still works. The estimates assume independent quotas.

## 2. Apply the database migration and start FastAPI

Check the target database before migrating. From the repository root in PowerShell run

~~~powershell
Set-Location dataplane
uv sync
uv run alembic upgrade head
uv run python main.py
~~~

Migration 0003 preserves existing teams as active with empty topics. Old key suffixes cannot be recovered. Downgrading removes revocation history and would restore access to revoked keys.

## 3. Start the portal in a second terminal

~~~powershell
Set-Location controlplane
npm.cmd ci
npm.cmd run dev
~~~

Open the local URL printed by Vite. Its /v1 proxy points to 127.0.0.1 port 8000. For production run npm run build, serve dist behind HTTPS and proxy /v1 to FastAPI. Restrict admin routes to a private network and rate-limit admin login attempts at ingress. HTTP Basic credentials are kept in React memory until sign-out or reload. Sign-out clears local state. There is no server session.

## 4. Verify

Run npm run build and, with playwright-core and its Chromium installed, node smoke.cjs from controlplane. The browser test intercepts requests locally with fixtures. PLAYWRIGHT_PATH and CHROMIUM can point to existing installations. Run uv run pytest from dataplane for backend coverage.

A new key appears once. If a create response is lost, refresh the list and revoke the inaccessible key before creating a replacement. The portal accepts optional hourly INR and token limits, saves a team routing policy and stores up to 50 unique topics per team.

## Hourly tokens

The API Keys page shows a snapshot of the current UTC hour. Refresh for the latest
usage. Blue shows consumed tokens and amber shows active holds. Remaining tokens
are calculated from the current limit minus both counters. A blank limit means
unlimited. Zero pauses model calls when the limit takes effect.

Set both budgets during key creation. The table is read-only for budgets. Update existing values directly in PostgreSQL. Existing hourly records keep their limit until reset. GET /v1/teams returns hourly_budget with
current counters, window_start, resets_at and the effective token_limit.
