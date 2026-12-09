# Hocwacht

Webhook relay, replay, and observability platform.

Hocwacht receives webhooks, stores the raw payload, routes events to
destinations, and retries failed deliveries. This README is the living record of
what is built. Each feature gets a subsection under
[Implemented features](#implemented-features) when it lands.

---

## Implemented features

### Feature 1 — Runtime skeleton and request context

The stack boots reliably, every request carries an ID, configuration fails fast,
and shutdown is clean. This is the foundation for later features.

- **Configuration** (`hocwacht/core/config.py`): `pydantic-settings` model with the
  `HOCWACHT_` prefix. Required values have no defaults, so a missing secret or
  dependency URL stops the process at startup with a readable message instead of
  failing on the first request. Environment variables take precedence over `.env`.
- **App factory** (`hocwacht/main.py`): `create_app(settings=None)` builds an
  isolated `FastAPI` instance with lifespan, middleware, exception handlers, and
  routers. `hocwacht.main:app` is also available lazily for conventional
  entrypoints.
- **Request context** (`hocwacht/core/request_context.py`): every HTTP request
  gets a request ID (a valid incoming `X-Request-ID` is reused, otherwise a UUID
  is generated), bound to a `contextvar`, echoed as `X-Request-ID` on every
  response, and logged.
- **Structured logging** (`hocwacht/core/logging.py`): `structlog` + stdlib JSON
  output. Every line includes `service`, `environment`, and `request_id` (or `-`
  outside a request). Uvicorn, SQLAlchemy, Alembic, and Celery log through the
  same formatter.
- **Dependencies** (`hocwacht/api/deps.py`, `hocwacht/db/session.py`): async
  SQLAlchemy engine/session factory, Redis client, and S3 client are created in
  the lifespan and exposed as FastAPI dependencies. Sessions are request-scoped;
  there is no global mutable session.
- **Health checks** (`hocwacht/api/v1/endpoints/health.py`): `/health` is
  liveness only; `/health/ready` checks PostgreSQL, Redis, and S3 concurrently
  with a timeout and returns `200` or `503`.
- **Graceful shutdown**: the lifespan closes Redis, disposes the SQLAlchemy
  engine, and closes the S3 client. Uvicorn gets a 30s graceful-shutdown window,
  and Celery workers use a warm shutdown.
- **Celery skeleton** (`hocwacht/workers/celery_app.py`): worker, beat, and
  Flower boot with JSON serialization and no task definitions yet.

### Feature 2 — Tenancy, API keys, and audit primitive

Every admin request resolves to a `Principal` (organization, actor, role,
scopes). Tenant-scoped queries always use the principal's `org_id`, never a
value supplied by the client. Mutations write an audit row in the same
transaction as the change.

- **Schema** (`alembic/versions/000001_tenancy.py`): `organizations`, `users`,
  `api_keys`, and `audit_logs`. `api_keys` stores only the public prefix, a
  SHA-256 key hash, scopes, `expires_at`, `revoked_at`, and usage timestamps.
- **API key format** (`hocwacht/core/security.py`): `hoc_live_<prefix>_<secret>`
  with a 16-hex-character prefix and a 64-hex-character secret. Keys are
  generated with `secrets.token_hex`; verification uses a constant-time
  comparison of SHA-256 hashes. The raw key is returned exactly once at
  creation and is never stored or logged. A fast hash is appropriate because
  the secret is 256 bits of randomness; bcrypt would only add per-request
  latency.
- **Authentication** (`hocwacht/api/auth.py`): the bearer token is parsed, the
  key is loaded by prefix, its hash is verified, and revocation, expiry, user,
  and organization status are checked. All failures return the same `401` so a
  caller cannot distinguish an unknown key from a revoked or expired one.
- **Principal and policy** (`hocwacht/core/context.py`,
  `hocwacht/core/policy.py`): a request is authorized only when both the
  actor's role and the key's scopes allow the action. `org_id` always comes
  from the stored key.
- **Audit** (`hocwacht/services/audit/audit_service.py`): `record(...)` adds an
  `audit_logs` row to the caller's session. The endpoint commits the mutation
  and the audit row together; if the audit write fails, both roll back.
- **Bootstrap** (`scripts/bootstrap_org.py`): creates one organization, one
  user, and one API key in a single transaction, then prints the raw key once.
  It is a script, not a public endpoint.

Roles and permissions:

| Role | Permissions |
| --- | --- |
| `owner`, `admin` | `read`, `keys:manage`, `config:delete`, `sources:manage`, `destinations:manage`, `rules:manage`, `replay:execute` |
| `developer` | `read`, `sources:manage`, `destinations:manage`, `rules:manage`, `replay:execute` |
| `viewer` | `read` |

A key's scopes default to every permission of its user's role and can never
exceed it. Revoking a key belonging to another organization returns `404`, not
`403`, so its existence is not confirmed.

### Continuous integration

`.github/workflows/ci.yml` runs on every push and pull request:

| Job | Purpose |
| --- | --- |
| `lint` | Ruff check + format check over `hocwacht`, `tests`, `alembic`, and `scripts` (pinned version for local/CI parity). |
| `test` | Pytest on Python 3.14 against a PostgreSQL 16 service; the test database is created and migrated automatically. |
| `docker-smoke` | Builds the Compose stack, waits for `/health`, asserts `/health/ready` is `200`, verifies `X-Request-ID` echo, bootstraps a tenant and resolves it via `/v1/principal`, and asserts readiness flips to `503` (liveness stays `200`) while Redis is stopped. |

---

## Prerequisites

- Docker with Compose v2.
- Python **3.14** for local development. The Docker base image is
  `python:3.14-slim`; keep local and container versions in sync.

---

## Quick start (Docker)

```bash
cp .env.example .env
docker compose up --build
```

Services and default ports:

| Service | Port(s) | Notes |
| --- | --- | --- |
| `api` | `8000` | FastAPI / Uvicorn (factory mode, no reload) |
| `postgres` | `5432` | PostgreSQL 16 |
| `redis` | `6379` | Redis 7, AOF enabled |
| `seaweedfs` | `8333` (S3), `9333` (master) | Payload object storage |
| `flower` | `5555` | Celery monitoring |

Auxiliary containers run once: `migrate` applies Alembic migrations and
`createbucket-seaweed` creates the payload bucket. `docker compose ps` shows
their exit status.

Verify the API:

```bash
curl -i http://localhost:8000/health
curl -i http://localhost:8000/health/ready
```

Both should return `200` and include an `X-Request-ID` header. If Redis,
PostgreSQL, or S3 is unavailable, `/health/ready` returns `503` while `/health`
still returns `200`.

Stop the stack:

```bash
docker compose down          # keep volumes
docker compose down -v       # also remove Postgres/Redis/SeaweedFS data
```

### Bootstrap a tenant

There is no public registration endpoint. Create the first organization, user,
and API key with the bootstrap script:

```bash
docker compose exec api python scripts/bootstrap_org.py \
  --org-name "Acme" \
  --org-slug acme \
  --email owner@acme.test
```

The command prints the raw API key once; store it immediately. Options include
`--role` (`owner`, `admin`, `developer`, `viewer`), `--key-name`, `--scopes`,
and `--expires-days`. The script creates the organization, user, key, and their
audit rows in one transaction.

To run it from the host instead, point it at the Compose database and use the
same virtual environment as local development:

```bash
export HOCWACHT_DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/hocwacht
.venv/bin/python scripts/bootstrap_org.py \
  --org-name "Acme" --org-slug acme --email owner@acme.test
```

---

## Local development

Create a virtual environment with Python 3.14 and install dependencies:

```bash
python3.14 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
```

Your local `.env` (created from `.env.example`) uses Docker Compose hostnames
(`postgres`, `redis`, `seaweedfs`). When running the API on the host against the
Compose dependencies, override those URLs (environment variables win over
`.env`):

```bash
export HOCWACHT_DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/hocwacht
export HOCWACHT_REDIS_URL=redis://localhost:6379/0
export HOCWACHT_S3_ENDPOINT_URL=http://localhost:8333

.venv/bin/uvicorn hocwacht.main:create_app --factory --port 8000 --no-access-log
```

---

## Configuration

All application settings use the `HOCWACHT_` prefix. Required variables:

| Variable | Purpose |
| --- | --- |
| `HOCWACHT_SECRET_KEY` | Application signing secret (min 8 characters). |
| `HOCWACHT_DATABASE_URL` | SQLAlchemy async URL, e.g. `postgresql+psycopg://...`. |
| `HOCWACHT_REDIS_URL` | Redis URL used by the API. |
| `HOCWACHT_S3_ENDPOINT_URL` | S3-compatible endpoint (SeaweedFS). |
| `HOCWACHT_S3_ACCESS_KEY` | S3 access key. |
| `HOCWACHT_S3_SECRET_KEY` | S3 secret key. |
| `HOCWACHT_S3_BUCKET_PAYLOADS` | Bucket for stored payloads. |

Optional variables (with defaults) include `HOCWACHT_ENVIRONMENT`,
`HOCWACHT_DEBUG`, `HOCWACHT_LOG_LEVEL`, `HOCWACHT_LOG_JSON`,
`HOCWACHT_API_V1_PREFIX` (default `/v1`), `HOCWACHT_CELERY_BROKER_URL`,
`HOCWACHT_CELERY_RESULT_BACKEND`, `HOCWACHT_S3_REGION`,
`HOCWACHT_READINESS_TIMEOUT_SECONDS`, and
`HOCWACHT_SHUTDOWN_TIMEOUT_SECONDS`. See `.env.example` for the full set.

Missing required values produce an immediate error such as:

```text
RuntimeError: Invalid Hocwacht configuration. Missing or invalid environment variables:
  HOCWACHT_DATABASE_URL: Field required
  ...
```

Official Postgres image variables (`HOCWACHT_POSTGRES_DB`,
`HOCWACHT_POSTGRES_USER`, `HOCWACHT_POSTGRES_PASSWORD`) are mapped into
`HOCWACHT_DATABASE_URL` by Compose.

---

## API

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/health` | Liveness. Always `200` while the process can serve requests. |
| `GET` | `/health/ready` | Readiness. `200` only when PostgreSQL, Redis, and S3 respond; otherwise `503`. |
| `GET` | `/v1/principal` | Describe the authenticated organization, user, role, and key scopes. |
| `POST` | `/v1/api-keys` | Create a key. Returns the raw key once in `key`; requires `keys:manage`. |
| `GET` | `/v1/api-keys` | List the caller's organization's keys without hashes or raw values. |
| `DELETE` | `/v1/api-keys/{key_id}` | Revoke a key in the caller's organization. Returns `204`; cross-org IDs return `404`. |

Authenticate with a bearer token:

```bash
curl http://localhost:8000/v1/principal \
  -H "Authorization: Bearer hoc_live_<prefix>_<secret>"
```

Error responses include `code` and `request_id` alongside `detail`. Validation
errors additionally include an `errors` list. Authentication failures return
`401`; role or scope failures return `403`; resources in another organization
return `404`.

## API documentation

The OpenAPI spec is committed at `docs/openapi.json` and rendered by
`docs/index.html` (Swagger UI via CDN).

Regenerate the spec from the FastAPI app:

```bash
.venv/bin/python scripts/export_openapi.py
```

When the API is running, the same spec is also available at
`/openapi.json` (Swagger UI: `/docs`, ReDoc: `/redoc`).


`.github/workflows/docs.yml` re-exports `docs/openapi.json` on pushes to
`master` and commits the result when it changes.

---

## Observability

- **Request IDs**: send `X-Request-ID` to propagate your own ID (letters, digits,
  `.`, `_`, `:`, `-`; max 128 chars). Invalid or missing values get a generated
  UUID. The ID is present on every response and on every related log line.
- **Logs**: JSON on stdout, for example:

```json
{"event":"http_request_completed","level":"info","service":"hocwacht","environment":"local","request_id":"...","method":"GET","path":"/health","status_code":200,"duration_ms":2.37}
```

Set `HOCWACHT_LOG_JSON=false` for human-readable console output in development.

---

## Testing and linting

Tenancy tests use a real PostgreSQL database. Start one with Compose:

```bash
docker compose up -d postgres
```

The test suite creates the `hocwacht_test` database if needed and applies Alembic
migrations once per session. Override the server with
`HOCWACHT_TEST_DATABASE_URL` (the default is
`postgresql+psycopg://postgres:postgres@localhost:5432/hocwacht_test`).

```bash
.venv/bin/pytest -q tests
.venv/bin/ruff check hocwacht tests alembic scripts
.venv/bin/ruff format --check hocwacht tests alembic scripts
```

Current coverage:

- `tests/unit/test_config.py` — fail-fast configuration.
- `tests/unit/test_security.py` — API key format, parsing, hashing, and
  constant-time verification.
- `tests/integration/test_health.py` — liveness, readiness `200`/`503`,
  `X-Request-ID` echo, and request IDs on HTTP/unhandled errors.
- `tests/integration/test_tenancy.py` — principal resolution, `401` for
  missing/invalid/revoked/expired keys, role and scope enforcement, raw key
  returned once and never listed or stored, cross-org `404`, create/revoke
  audit rows, atomic audit rollback, and bootstrap.

---

## Repository layout

```text
hocwacht/
  api/            # dependencies, authentication, versioned routers/endpoints
  core/           # config, logging, request context, security, policy, exceptions
  db/             # SQLAlchemy base, metadata, mixins, engine/session factory
  models/         # organizations, users, API keys, audit logs
  repositories/   # tenant-scoped database queries
  schemas/        # request/response models
  services/       # audit and tenancy (API key issuance, bootstrap)
  utils/          # shared time and helper modules
  workers/        # Celery application (placeholder tasks)
  main.py         # create_app(), lifespan, entrypoint
alembic/          # migrations (000001_tenancy)
database/         # SQL schema and seeds
docs/             # OpenAPI spec, Swagger UI page, ERD
scripts/          # bootstrap_org.py, export_openapi.py
tests/            # unit and integration tests
.github/workflows/ci.yml
Dockerfile
docker-compose.yml
requirements.txt
requirements-dev.txt
```

---

## Database schema

The source of truth for the schema is the SQLAlchemy models in `hocwacht/models/`
and the Alembic migrations in `alembic/versions/`. For the current tenancy
migration:

- Migration: `alembic/versions/000001_tenancy.py`
- Render SQL: `HOCWACHT_DATABASE_URL=... .venv/bin/alembic upgrade head --sql > tenancy.sql`
- Dump live schema: `docker compose exec -T postgres pg_dump -U postgres -d hocwacht --schema-only > schema.sql`

ERD (current schema):

![Hocwacht ERD](docs/hocwacht_ERD.svg)

---

## Not built yet

The package skeleton contains modules for webhook ingestion, routing, delivery,
retries, and replay, but they are empty placeholders. They will be documented
here as each feature lands.
