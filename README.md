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

### Continuous integration

`.github/workflows/ci.yml` runs on every push and pull request:

| Job | Purpose |
| --- | --- |
| `lint` | Ruff check + format check (pinned version for local/CI parity). |
| `test` | Pytest on Python 3.14. |
| `docker-smoke` | Builds the Compose stack, waits for `/health`, asserts `/health/ready` is `200`, verifies `X-Request-ID` echo, and asserts readiness flips to `503` (liveness stays `200`) while Redis is stopped. |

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
`HOCWACHT_CELERY_BROKER_URL`, `HOCWACHT_CELERY_RESULT_BACKEND`,
`HOCWACHT_S3_REGION`, `HOCWACHT_READINESS_TIMEOUT_SECONDS`, and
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

Error responses include `code` and `request_id` alongside `detail`. Validation
errors additionally include an `errors` list.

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

```bash
.venv/bin/pytest -q tests
.venv/bin/ruff check hocwacht tests alembic
.venv/bin/ruff format --check hocwacht tests alembic
```

Tests do not require running dependencies: readiness checks are stubbed in the
health tests, and the engine/Redis/S3 clients connect lazily. Current coverage:

- `tests/unit/test_config.py` — fail-fast configuration.
- `tests/integration/test_health.py` — liveness, readiness `200`/`503`,
  `X-Request-ID` echo, and request IDs on HTTP/unhandled errors.

---

## Repository layout

```text
hocwacht/
  api/            # dependencies and versioned routers/endpoints
  core/           # config, logging, request context, exceptions
  db/             # SQLAlchemy base, metadata, engine/session factory
  workers/        # Celery application (placeholder tasks)
  main.py         # create_app(), lifespan, entrypoint
alembic/          # migrations
database/         # SQL schema and seeds
tests/            # unit and integration tests
.github/workflows/ci.yml
Dockerfile
docker-compose.yml
requirements.txt
requirements-dev.txt
```

---

## Not built yet

The package skeleton contains modules for webhook ingestion, routing, delivery,
retries, replay, and auditing, but they are empty placeholders. They will be
documented here as each feature lands.
