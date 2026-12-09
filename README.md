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

### Feature 3 — Sources and destinations

Users can register webhook **sources** and delivery **destinations**. Source
signing secrets and destination header values are encrypted at rest with
AES-256-GCM. Destination URLs are checked against an SSRF policy. Every update
is protected by optimistic concurrency, with the resource version exposed as
the ETag.

- **Schema** (`alembic/versions/000002_sources_destinations.py`): `sources` and
  `destinations`, both scoped to an organization and both carrying
  `version integer NOT NULL DEFAULT 1`. Deleting sets `deleted_at` and bumps
  the version; rows stay for audit and delivery history.
- **Sources** (`hocwacht/services/sources/source_service.py`): the server
  generates the signing secret with `secrets.token_urlsafe(32)`. It is returned
  exactly once, at creation or rotation, and only its ciphertext is stored.
  `slug` is derived from the name, immutable, and unique per organization
  (collisions become `-2`, `-3`, ...). The UUID `id` is the stable machine
  identifier for ingestion URLs.
- **Destinations** (`hocwacht/services/destinations/destination_service.py`):
  accept `url`, `method` (`POST`/`PUT`/`PATCH`), `timeout_seconds`,
  `retry_policy` (`none`/`fixed`/`exponential`), `max_attempts`,
  `rate_limit_per_minute`, and an optional header map. Header values are
  encrypted as one JSON object; API responses expose only sorted
  `header_names`, never values or ciphertext.
- **SSRF policy** (`hocwacht/core/url_safety.py`): URLs must use HTTP(S), have
  no embedded credentials, and resolve only to globally routable addresses.
  Loopback, private, link-local, shared/CGNAT, reserved, multicast, IPv4-mapped
  IPv6, and cloud-metadata addresses are rejected. DNS is resolved during
  validation and every resolved address is checked. Local development can opt
  out with `HOCWACHT_SSRF_ALLOW_PRIVATE_TARGETS=true` or name specific hosts in
  `HOCWACHT_SSRF_ALLOW_HOSTS`.
- **Encryption** (`hocwacht/core/encryption.py`): AES-256-GCM with a random
  12-byte nonce. Ciphertexts are serialised as
  `v1:<urlsafe-base64(nonce||ciphertext||tag)>`; the `v1:` prefix leaves room
  for future key versions. The key comes from the required
  `HOCWACHT_ENCRYPTION_KEY` setting (base64-encoded 32 bytes). Associated data
  separates source secrets from destination headers, so a ciphertext cannot be
  moved between fields.
- **Optimistic concurrency** (`hocwacht/core/etag.py`): `GET` responses return
  `ETag: "<version>"`. `PATCH` requires `If-Match`; a missing header is `428`,
  a stale version is `412`, and a malformed value is `400`. The update itself is
  a single `UPDATE ... WHERE org_id = ? AND id = ? AND version = ?` that also
  increments `version`; zero affected rows means `412`.
- **Tenant isolation**: `org_id` always comes from the authenticated principal
  and is rejected as an input field. Cross-organization access returns `404`.
- **Audit**: `source.created`, `source.updated`, `source.secret_rotated`,
  `source.deleted`, `destination.created`, `destination.updated`, and
  `destination.deleted` are written in the same transaction as the change.

Source and destination permissions:

| Operation | Permission |
| --- | --- |
| List/get sources or destinations | `read` |
| Create/update a source, rotate its secret | `sources:manage` |
| Create/update a destination | `destinations:manage` |
| Delete a source or destination | `config:delete` |

Secret rotation replaces the stored secret immediately; the previous secret
stops being valid as soon as the new one is issued. This is the simplest safe
default. If zero-downtime rotation is needed later, keep the previous
ciphertext in a short overlap window.

### Feature 4 — Webhook ingestion and event store

`POST /v1/webhooks/{source_id}` receives a signed webhook. It does **not** use a
bearer API key: the source signature is the authentication. The source row is
looked up by ID, and its `org_id` determines the tenant, so a client can never
supply or spoof an organization.

- **Schema** (`alembic/versions/000003_events.py`): `events` plus a new
  `sources.max_payload_bytes` column (default 1 MiB, maximum 10 MiB). Events
  store `org_id`, `source_id`, `provider`, `external_event_id`, `event_type`,
  `occurred_at`, `idempotency_key`, `payload` (JSONB), `raw_body` (bytea),
  `status` (`received` until routing lands), and timestamps. The unique index
  `(org_id, source_id, idempotency_key)` is the deduplication authority.
- **Signature verification** (`hocwacht/core/signatures.py`): a pure function
  over the exact bytes received, using `hmac.compare_digest`. Three schemes are
  detected from headers:
  - `generic`: `X-Hocwacht-Timestamp` and `X-Hocwacht-Signature`
    (`sha256=<hex>` or bare hex) over `<timestamp>.<raw body>`.
  - `github`: `X-Hub-Signature-256` (`sha256=<hex>`) over the raw body.
    GitHub does not sign a timestamp, so tolerance does not apply.
  - `stripe`: `Stripe-Signature: t=<unix>,v1=<hex>` over
    `<timestamp>.<raw body>`.
  Timestamps outside `HOCWACHT_WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS` (default
  `300`) are rejected with `401`.
- **Request order** (`hocwacht/api/v1/endpoints/webhooks.py`): read the raw body
  before any JSON parsing, enforce the source payload limit (`413`), verify the
  signature and timestamp (`401`), require a JSON content type (`415`), then
  parse JSON (`400`). The body is read in chunks and capped, so a lying
  `Content-Length` cannot bypass the limit.
- **Adapters** (`hocwacht/services/ingestion/providers.py`): normalise provider
  metadata into `external_event_id`, `event_type`, `occurred_at`, and
  `payload`. GitHub uses `X-GitHub-Delivery` and `X-GitHub-Event`; Stripe uses
  `id`, `type`, and `created`; generic handlers read common body fields and
  fall back to `webhook.received` and the receipt time.
- **Idempotency** (`hocwacht/services/ingestion/idempotency.py`): the key
  prefers the provider event ID, then an explicit `Idempotency-Key` header,
  then a SHA-256 hash of the raw body. Redis claims the key with
  `SET hocwacht:idem:{org}:{source}:{key} NX EX 86400` as a fast path. If Redis
  is unavailable ingestion continues; the database unique index still prevents
  duplicates.
- **Responses**: a new event returns `202` with
  `{"event_id": "...", "status": "accepted"}`. A duplicate returns `200` with
  the original event ID and `status: "duplicate"`. Duplicates do not write a
  second audit row.
- **Audit and atomicity**: `event.received` is written in the same transaction
  as the event. The actor is the source (`actor_type = "source"`,
  `actor_id = source_id`). If the audit insert fails, the event insert rolls
  back too.
- **Raw payload storage**: `raw_body` preserves replay fidelity and `payload`
  holds the normalised JSON. Payloads are capped per source, so inline storage
  stays bounded; object storage can be introduced later without changing the
  API.

Example generic signature in Python:

```python
import hashlib, hmac, time

timestamp = int(time.time())
digest = hmac.new(
    secret.encode(),
    f"{timestamp}.".encode() + raw_body,
    hashlib.sha256,
).hexdigest()
headers = {
    "Content-Type": "application/json",
    "X-Hocwacht-Timestamp": str(timestamp),
    "X-Hocwacht-Signature": f"sha256={digest}",
}
```

### Continuous integration

`.github/workflows/ci.yml` runs on every push and pull request:

| Job | Purpose |
| --- | --- |
| `lint` | Ruff check + format check over `hocwacht`, `tests`, `alembic`, and `scripts` (pinned version for local/CI parity). |
| `test` | Pytest on Python 3.14 against a PostgreSQL 16 service; the test database is created and migrated automatically. |
| `docker-smoke` | Builds the Compose stack, waits for `/health`, asserts `/health/ready` is `200`, verifies `X-Request-ID` echo, bootstraps a tenant and resolves it via `/v1/principal`, runs `scripts/smoke_feature3.py` (source secret-once, ETag `428`/`412`, destination SSRF rejection, header redaction, soft delete, audit rows), runs `scripts/smoke_feature4.py` (signed webhook `202`, duplicate `200`, invalid signature `401`, malformed JSON `400`, non-JSON `415`, oversize `413`, event/audit rows), and asserts readiness flips to `503` (liveness stays `200`) while Redis is stopped. |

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
| `HOCWACHT_ENCRYPTION_KEY` | Base64-encoded 32-byte AES-256-GCM key for secrets at rest. Generate with `openssl rand -base64 32`. |

Optional variables (with defaults) include `HOCWACHT_ENVIRONMENT`,
`HOCWACHT_DEBUG`, `HOCWACHT_LOG_LEVEL`, `HOCWACHT_LOG_JSON`,
`HOCWACHT_API_V1_PREFIX` (default `/v1`), `HOCWACHT_CELERY_BROKER_URL`,
`HOCWACHT_CELERY_RESULT_BACKEND`, `HOCWACHT_S3_REGION`,
`HOCWACHT_READINESS_TIMEOUT_SECONDS`, `HOCWACHT_SHUTDOWN_TIMEOUT_SECONDS`,
`HOCWACHT_SSRF_ALLOW_PRIVATE_TARGETS` (default `false`),
`HOCWACHT_SSRF_ALLOW_HOSTS` (comma-separated allowlist), and
`HOCWACHT_WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS` (default `300`). See
`.env.example` for the full set.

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
| `POST` | `/v1/sources` | Create a source. Returns the signing secret once; requires `sources:manage`. |
| `GET` | `/v1/sources` | List the caller's organization's sources. |
| `GET` | `/v1/sources/{source_id}` | Get a source. Returns an `ETag` version. |
| `PATCH` | `/v1/sources/{source_id}` | Update a source. Requires `If-Match`; `428` when missing, `412` when stale. |
| `DELETE` | `/v1/sources/{source_id}` | Soft-delete a source. Returns `204`; requires `config:delete`. |
| `POST` | `/v1/sources/{source_id}/rotate-secret` | Rotate the signing secret and return the new value once. |
| `POST` | `/v1/destinations` | Create a destination after SSRF validation; requires `destinations:manage`. |
| `GET` | `/v1/destinations` | List destinations with header names only. |
| `GET` | `/v1/destinations/{destination_id}` | Get a destination. Returns an `ETag` version. |
| `PATCH` | `/v1/destinations/{destination_id}` | Update a destination. Requires `If-Match`. |
| `DELETE` | `/v1/destinations/{destination_id}` | Soft-delete a destination. Returns `204`; requires `config:delete`. |
| `POST` | `/v1/webhooks/{source_id}` | Receive a signed webhook. No bearer key; the source signature authenticates the request. |

Authenticate admin calls with a bearer token:

```bash
curl http://localhost:8000/v1/principal \
  -H "Authorization: Bearer hoc_live_<prefix>_<secret>"
```

Create a source and update it with its ETag:

```bash
curl -X POST http://localhost:8000/v1/sources \
  -H "Authorization: Bearer $HOCWACHT_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"name": "Stripe Events", "description": "Stripe webhooks"}'

curl -X PATCH http://localhost:8000/v1/sources/<source_id> \
  -H "Authorization: Bearer $HOCWACHT_API_KEY" \
  -H 'If-Match: "1"' \
  -H "Content-Type: application/json" \
  -d '{"name": "Stripe production"}'
```

Create a destination (private or loopback URLs are rejected by default):

```bash
curl -X POST http://localhost:8000/v1/destinations \
  -H "Authorization: Bearer $HOCWACHT_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Billing service",
    "url": "https://example.com/hooks/hocwacht",
    "method": "POST",
    "retry_policy": "exponential",
    "max_attempts": 5,
    "headers": {"Authorization": "Bearer destination-token"}
  }'
```

The response lists `header_names` (`["Authorization"]`) and never the header
value. Signing secrets and destination header values are only ever visible in
the request that creates or rotates them.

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
- `tests/unit/test_encryption.py` — AES-GCM round trips, nonce uniqueness,
  tamper/AAD/wrong-key detection, version prefixes, and key validation.
- `tests/unit/test_source_slug.py` — slug normalisation, uniqueness, and length.
- `tests/unit/test_url_safety.py` — SSRF acceptance/rejection, DNS re-checks,
  and development allowlist escape hatches.
- `tests/unit/test_signature_verifier.py` — generic, GitHub, and Stripe
  signatures, timestamp tolerance, tampering, and malformed headers.
- `tests/unit/test_provider_adapters.py` — normalisation of generic, GitHub,
  and Stripe metadata and timestamps.
- `tests/unit/test_idempotency_service.py` — key precedence, hashing, Redis
  `SET NX EX`, and fail-open behaviour.
- `tests/integration/test_health.py` — liveness, readiness `200`/`503`,
  `X-Request-ID` echo, and request IDs on HTTP/unhandled errors.
- `tests/integration/test_tenancy.py` — principal resolution, `401` for
  missing/invalid/revoked/expired keys, role and scope enforcement, raw key
  returned once and never listed or stored, cross-org `404`, create/revoke
  audit rows, atomic audit rollback, and bootstrap.
- `tests/integration/test_sources_api.py` — secret returned once and encrypted
  at rest, slug uniqueness, `428`/`412`/`400` If-Match handling, version bumps,
  rotation, soft delete, cross-org `404`, and role permissions.
- `tests/integration/test_destinations_api.py` — SSRF rejection, header
  encryption with names-only responses, `org_id` rejection, ETag updates,
  unsafe URL rejection on patch, soft delete, cross-org `404`, and roles.
- `tests/integration/test_webhook_ingestion.py` — valid/invalid/expired
  signatures, malformed JSON `400`, non-JSON `415`, oversize `413`, provider
  adapters, duplicate IDs, `org_id` isolation through the source lookup, secret
  rotation, atomic event/audit rollback, and 100 concurrent duplicates creating
  one row.

---

## Repository layout

```text
hocwacht/
  api/            # dependencies, authentication, versioned routers/endpoints
  core/           # config, logging, request context, security, policy, encryption, signatures, SSRF, ETag, exceptions
  db/             # SQLAlchemy base, metadata, mixins, engine/session factory
  models/         # organizations, users, API keys, audit logs, sources, destinations, events
  repositories/   # tenant-scoped database queries
  schemas/        # request/response models
  services/       # audit, tenancy, sources, destinations, ingestion
  utils/          # shared time and helper modules
  workers/        # Celery application (placeholder tasks)
  main.py         # create_app(), lifespan, entrypoint
alembic/          # migrations (000001_tenancy, 000002_sources_destinations, 000003_events)
database/         # SQL schema and seeds
docs/             # OpenAPI spec, Swagger UI page, ERD
scripts/          # bootstrap_org.py, export_openapi.py, smoke_feature3.py, smoke_feature4.py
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
and the Alembic migrations in `alembic/versions/`. Current migrations:

- `alembic/versions/000001_tenancy.py` — `organizations`, `users`, `api_keys`,
  `audit_logs`.
- `alembic/versions/000002_sources_destinations.py` — `sources`, `destinations`.
  Both have `version integer NOT NULL DEFAULT 1` for optimistic concurrency and
  `deleted_at` for soft deletion. `sources.signing_secret_encrypted` and
  `destinations.headers_encrypted` hold AES-GCM ciphertexts, never plaintext.
- `alembic/versions/000003_events.py` — `events` plus
  `sources.max_payload_bytes`. Events carry the provider metadata, normalised
  `payload` (JSONB), the exact `raw_body` (bytea), a `status` of `received`,
  and a unique `(org_id, source_id, idempotency_key)` index.

Useful commands:

```bash
# Render the whole schema as SQL
HOCWACHT_DATABASE_URL=... .venv/bin/alembic upgrade head --sql > schema.sql

# Dump the live schema
docker compose exec -T postgres pg_dump -U postgres -d hocwacht --schema-only > schema.sql
```

ERD (currently shows the tenancy tables; sources, destinations, and events are
described above and in `docs/openapi.json`):

![Hocwacht ERD](docs/hocwacht_ERD.svg)

---

## Not built yet

The package skeleton still contains modules for routing, delivery, retries, and
replay, but they are empty placeholders. They will be documented here as each
feature lands.
