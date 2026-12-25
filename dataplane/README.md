# Tomato dataplane

Use Python 3.11+ and uv. Set POSTGRES_DATABASE_CONNECTION_STRING in the
.env file beside pyproject.toml (see .env.example) or in the process environment.
Use a PostgreSQL URI with URL-encoded credentials. The database must exist.

Run from this directory after checking the target database.

```powershell
uv sync
uv run alembic upgrade head
uv run python main.py
```

The development server binds to 127.0.0.1:8000. Keep it private because
team creation is unauthenticated. Anyone with access can issue keys.

## Create a team

```powershell
$team = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/v1/teams -ContentType application/json -Body '{"name":"Engineering","rpm":100,"monthly_budget":500.00}'
```

Save `$team.api_key` securely. The response is the only opportunity to
retrieve it. PostgreSQL stores the SHA-256 digest. Budgets are in USD.
RPM and budget enforcement are deferred.

Future completion handlers can call
`await authenticate_team(api_key, session)` from `app.auth` with the raw
key and an async SQLAlchemy session. It returns the team ID, RPM and
budget in a TeamContext, or None for an invalid key. Database errors propagate.

## Tests

Run `uv run python -m pytest -q` for in-memory SQLite tests. For PostgreSQL,
set TEST_POSTGRES_URL to a disposable database URI, set
POSTGRES_DATABASE_CONNECTION_STRING to that same URI in the test shell,
run `uv run alembic upgrade head`, then run the tests. Tests insert rows
and leave them in the disposable database.
