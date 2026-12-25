# Tomato gateway API key authentication

**Status** — Draft for review. FastAPI and PostgreSQL are confirmed. The only endpoint is `POST /v1/teams`. Key validation is an internal Python helper.

## Goal

Issue one API key per team. When called with a team key, the helper hashes it, looks up the team in PostgreSQL, and returns the team ID, requests per minute (RPM), and monthly budget.

This phase retrieves the limits. Enforcement, usage tracking, caching, key rotation, and support for multiple active keys per team are deferred.

## Decisions to review

- [ ] Confirm budgets use USD with two decimal places and zero is a valid budget.
- [ ] Confirm the proposed Python stack of async SQLAlchemy 2.0, asyncpg, Alembic, and Pydantic.

## PostgreSQL configuration

Read `POSTGRES_DATABASE_CONNECTION_STRING` from the environment. For local development, load `dataplane/.env`. Keep the connection string out of logs and version control. Use the same setting for the application and Alembic.

## PostgreSQL schema

Create a `teams` table using an Alembic migration. All fields are required.

| Column | PostgreSQL type | Rules |
| --- | --- | --- |
| `id` | `UUID` | Generated primary key |
| `name` | `VARCHAR(255)` | Trim whitespace and reject blank names |
| `rpm` | `INTEGER` | Greater than zero |
| `api_key_hash` | `VARCHAR(64)` | Unique, indexed SHA-256 digest in hexadecimal |
| `monthly_budget` | `NUMERIC(12,2)` | Nonnegative amount in USD |
| `created_at` | `TIMESTAMPTZ` | Defaults to the insertion time |

## Proposed API

### Create a team

`POST /v1/teams` accepts requests without authentication for now. Anyone who can reach this endpoint can create a team, set its limits, and obtain a key. Keep it private during this phase.

Example request body

```json
{
  "name": "Engineering",
  "rpm": 100,
  "monthly_budget": 500.00
}
```

Generate 32 random bytes with Python's `secrets` module, encode them using URL-safe Base64, and prepend `sk-tomato-`. Hash the entire resulting key, including its prefix, using SHA-256. Store only the hexadecimal digest. Return the plaintext key once, after the database commit succeeds.

Example response for `201 Created`

```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "name": "Engineering",
  "rpm": 100,
  "monthly_budget": 500.00,
  "api_key": "sk-tomato-<generated-secret>"
}
```

### Internal key validation helper

```python
async def authenticate_team(api_key: str, session: AsyncSession) -> TeamContext | None:
    ...
```

Hash the supplied key and look up its digest in PostgreSQL. Return a `TeamContext` containing `team_id`, `rpm`, and `monthly_budget`, or `None` for an empty or unknown key. Propagate database errors so callers can distinguish outages from invalid keys.

A future completion handler will extract the bearer token and call this function directly. The helper has no HTTP or FastAPI dependencies.

### Team creation errors and sensitive data

- Return `422 Unprocessable Entity` for invalid team creation fields.
- Return `503 Service Unavailable` when PostgreSQL is unavailable.
- Set `Cache-Control: no-store` on the creation response. Keep credentials, authorization headers, and hashes out of logs and error details. Never return the hash.

## Implementation checklist

- [ ] Configure the FastAPI application, dependencies, and environment settings. Document `POSTGRES_DATABASE_CONNECTION_STRING` in `dataplane/.env.example` with a placeholder.
- [ ] Add async database sessions, the team model, and the migration with database constraints.
- [ ] Define Pydantic request and response models. Use decimal arithmetic for budgets.
- [ ] Implement key generation and hashing.
- [ ] Implement the internal helper in `app/auth.py` and select only the three team context fields.
- [ ] Register only `POST /v1/teams`.
- [ ] Add automated tests and document local setup, migrations, and example requests.

## Proposed file layout

Paths are relative to the Python project directory.

```text
app/
  main.py
  config.py
  database.py
  models.py
  schemas.py
  auth.py
  routes/
    teams.py
migrations/
tests/
.env.example
pyproject.toml
```

## Acceptance tests

- [ ] Apply the migration to an empty PostgreSQL database and verify constraints and unique hash lookup.
- [ ] Create a team without an authorization header. Verify the returned key hashes to the stored digest and no plaintext key is persisted.
- [ ] Call the helper directly with the issued key and verify the exact team ID, RPM, and budget. Repeat with a second team to check isolation.
- [ ] Verify the helper returns `None` for empty and unknown keys and propagates database failures.
- [ ] Reject blank names, nonpositive RPM, negative budgets, and amounts with more than two decimal places.
- [ ] Verify database outages produce a service error and failed inserts never return a key.
- [ ] Check logs, response bodies, and cache headers for unintended credential exposure.
