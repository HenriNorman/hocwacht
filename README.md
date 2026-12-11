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
- **Celery** (`hocwacht/workers/celery_app.py`): worker, beat, and Flower boot
  with JSON serialization. Beat dispatches the transactional outbox and scans
  for due retries; the worker executes deliveries with late acknowledgement and
  warm shutdown.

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
  stays bounded. Feature 8 moves large payloads to object storage while keeping
  the same API.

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

### Feature 5 — Routing rules and delivery scheduling

An accepted event is matched against the organization's rules and turned into
delivery rows and outbox records **in the same transaction** as the event.

- **Schema** (`alembic/versions/000004_routing_outbox.py`):
  - `routing_rules` — `org_id`, optional `source_id` (null matches every
    source), `destination_id`, `name`, `event_type_pattern`, `conditions`
    (JSONB), `priority`, `stop_on_match`, `enabled`, `version`, `deleted_at`,
    timestamps. Indexed on `(org_id, enabled, priority)`.
  - `deliveries` — `org_id`, `event_id`, `destination_id`, optional
    `routing_rule_id`, `delivery_mode` (`live`, `test`, `replay`), `status`
    (`pending` until the worker claims it), `attempts`, `next_attempt_at`,
    `last_error`, `delivered_at`, timestamps. A partial unique index guarantees
    at most one **live** delivery per `(event_id, destination_id)`; test and
    replay rows are exempt.
  - `outbox_events` — `org_id`, `aggregate_type`, `aggregate_id`, `event_type`,
    JSON `payload`, `status`, `available_at`, `dispatched_at`, `attempts`,
    `last_error`, timestamps. A unique `(aggregate_type, aggregate_id,
    event_type)` constraint prevents duplicate outbox rows for one delivery.
- **Evaluator** (`hocwacht/services/routing/routing_rule_evaluator.py`): a pure
  `matches(rule, event)` function over the canonical event (`source_id`,
  `event_type`, stored `payload`). Conditions are combined with AND and support
  `eq`, `ne`, `in`, `exists`, `gt`, `lt`, and `contains`; fields use dotted
  paths such as `data.amount` or `items.0.sku`. Event patterns are shell-style
  globs (`payment.*`, `*`). Disabled rules never match. Lower `priority` values
  run first; `stop_on_match` ends evaluation after that rule. A malformed rule
  is treated as a non-match so it cannot break ingestion.
- **Ingestion flow** (`hocwacht/api/v1/endpoints/webhooks.py`): insert the
  event, evaluate active rules, insert one live delivery per matched
  destination, insert an outbox row per delivery, write `event.received`, and
  commit. Routing runs inside a savepoint: a routing error is logged and the
  event plus its audit row still commit. Duplicate destinations across rules
  are collapsed.
- **Rule cache** (`hocwacht/services/routing/rule_cache.py`): active rules are
  cached in Redis per `(org, source)` for
  `HOCWACHT_ROUTING_RULES_CACHE_TTL_SECONDS` (default `30`). Every rule write
  invalidates all cached source variants for the organization. Redis failures
  fall back to PostgreSQL.
- **Outbox dispatcher** (`hocwacht/services/delivery/outbox_dispatcher.py`):
  claims pending rows with `FOR UPDATE SKIP LOCKED`, enqueues
  `hocwacht.execute_delivery`, then marks the row `dispatched`. Celery Beat runs
  `hocwacht.dispatch_outbox` every 5 seconds. Enqueue happens before the mark,
  so a crash in between re-enqueues the task; `execute_delivery` is idempotent.
  Failed enqueues stay pending and retry with bounded backoff.
- **Rule CRUD**: `POST/GET/PATCH/DELETE /v1/routing-rules`. PATCH requires
  `If-Match` (`428` when missing, `412` when stale) and bumps `version`.
  Mutations require `rules:manage`; reads require `read`. A rule's destination
  (and optional source) must belong to the caller's organization, otherwise the
  request returns `422` with `invalid_destination` or `invalid_source`.
- **Delivery execution**: routing writes delivery and outbox rows. The outbox
  dispatcher enqueues `hocwacht.execute_delivery`, which is implemented in
  Feature 6 below.

Example rule:

```json
{
  "name": "High-value paid payments",
  "destination_id": "…",
  "event_type_pattern": "payment.*",
  "conditions": [
    {"field": "data.status", "op": "eq", "value": "paid"},
    {"field": "data.amount", "op": "gt", "value": 100}
  ],
  "priority": 10,
  "stop_on_match": false
}
```

### Feature 6 — Delivery execution, attempts, retries, and dead-letter

The worker sends each delivery with `httpx`, records every attempt, retries
retryable failures with backoff and jitter, and dead-letters exhausted
deliveries.

- **Schema** (`alembic/versions/000005_delivery_attempts_dead_letter.py`):
  - `delivery_attempts` — `org_id`, `delivery_id`, `attempt_number`,
    `request_url`, `request_method`, `response_status_code`, capped
    `response_body`, `error_message`, `outcome`, `duration_ms`, `started_at`,
    `finished_at`, `created_at`. A unique `(delivery_id, attempt_number)`
    constraint keeps attempts ordered and gapless per delivery.
  - `dead_letter_entries` — `org_id`, `delivery_id`, `reason`, `last_error`,
    `attempts`, timestamps. One entry per delivery.
  - `deliveries.locked_at` plus `(status, next_attempt_at)` and
    `(status, locked_at)` indexes for the retry scanner and stale-claim
    recovery.
- **Retry policy** (`hocwacht/services/delivery/retry_policy.py`): pure and
  injectable, so it is exhaustively unit-tested. `next_retry_at(...)` returns an
  absolute UTC time or `None`:
  - `none` never retries;
  - `fixed` waits `base_delay`;
  - `exponential` waits `base_delay * 2^(attempt - 1)`, capped by
    `max_delay`;
  - full jitter multiplies the delay by a random fraction in `[0, 1]`,
    preventing a thundering herd. The random value and `now` are injectable for
    deterministic tests.

  Attempt numbers are one-based: the first failure is attempt `1`.
- **Failure classification**
  (`hocwacht/services/delivery/failure_classification.py`): a timeout,
  connection error, `5xx`, `429`, or `408` is **retryable**. Other `4xx` and
  redirects are **permanent**. An unparseable task payload, missing stored
  event/destination, or undecryptable destination headers is **poison** and is
  never retried.
- **Executor** (`hocwacht/services/delivery/delivery_executor.py`):
  1. Claim the row with `SELECT ... FOR UPDATE`, accepting `pending`/`queued`
     and stale `delivering` rows whose `locked_at` is older than
     `HOCWACHT_DELIVERY_LOCK_TIMEOUT_SECONDS`. A zero-row claim means another
     worker owns it or it is terminal, so the task is a no-op.
  2. Move it to `delivering` and commit the lease **before** the HTTP call.
  3. Decrypt destination headers, send the canonical `event.payload` JSON with
     `httpx`, disable redirects, and apply the destination timeout. Outbound
     headers include `X-Hocwacht-Delivery-Id`, `X-Hocwacht-Event-Id`, and
     `X-Hocwacht-Event-Type`; destination headers override defaults
     case-insensitively.
  4. Record the attempt and apply the outcome in a second short transaction.

  Success sets `delivered` and `delivered_at` and audits
  `delivery.succeeded`. A permanent failure sets `failed` and audits
  `delivery.failed`; it does **not** create a dead-letter row because retrying
  cannot help. A retryable failure sets `pending` plus `next_attempt_at` and
  audits `delivery.retry_scheduled`. When the destination's `max_attempts` is
  reached (or retries are disabled by a `none` policy), the delivery becomes
  `dead_lettered`, gets a `dead_letter_entries` row, and audits
  `delivery.dead_lettered`. Poison data skips straight to dead-letter.
- **Response storage**: the attempt stores at most
  `HOCWACHT_DELIVERY_RESPONSE_BODY_LIMIT_BYTES` (default `2048`) of the
  response body. Request headers and destination authentication material are
  never stored or logged.
- **Retry scanner**
  (`hocwacht/services/delivery/delivery_scheduler.py`): Beat runs
  `hocwacht.scan_deliveries` every
  `HOCWACHT_DELIVERY_SCAN_INTERVAL_SECONDS` (default `10`). It claims due rows
  with `FOR UPDATE SKIP LOCKED`, so concurrent scanners cannot double-enqueue
  the same delivery. It also reclaims stale `delivering` rows whose worker
  lease expired. Before committing it sets `queued` and a future
  `next_attempt_at` queue lease, which prevents an immediate duplicate enqueue
  if the enqueued broker message is lost.
- **Dead-letter API**: `POST /v1/dead-letter/{entry_id}/retry` resets
  `attempts`, queues the delivery, writes a `delivery.retry:<entry_id>` outbox
  row, deletes the dead-letter entry, and returns the delivery.
  `DELETE /v1/dead-letter/{entry_id}` dismisses only the dead-letter entry; the
  delivery stays `dead_lettered`.
- **Graceful shutdown**: Celery uses late acknowledgement, rejects tasks from
  lost workers, prefetches one task, and allows in-flight deliveries to finish
  within `HOCWACHT_SHUTDOWN_TIMEOUT_SECONDS`. A task is acknowledged only after
  the attempt and its new state are committed. If a worker dies mid-delivery,
  the stale `locked_at` lease lets a later task or the scanner reclaim it.
- **Concurrency**: delivery is I/O-bound. The default worker uses prefork
  concurrency `4`, with one in-flight task per child. Async or thread-based
  pools can be measured later without changing the durable workflow.

Delivery and dead-letter permissions:

| Operation | Permission |
| --- | --- |
| Get a delivery or its attempts, list/get dead-letter entries | `read` |
| Retry a dead-lettered delivery | `replay:execute` |
| Dismiss a dead-letter entry | `config:delete` |

Cross-organization delivery and dead-letter access returns `404`.

### Feature 7 — Event inspection, replay, and test mode

Operators can list and inspect stored events, follow their delivery history,
replay an event to one destination, and run a test delivery without touching
live state.

- **Schema** (`alembic/versions/000006_event_replay.py`):
  - `deliveries.replay_of_delivery_id` — nullable self-reference to the live
    delivery a replay came from. Replays never mutate the original event or
    delivery.
  - `replay_requests` — tenant-scoped `(org_id, idempotency_key)` unique
    records. Each row stores a SHA-256 request hash, the mode, the event,
    destination, and the replay delivery it created.
- **Event list** (`GET /v1/events`): keyset pagination ordered by
  `received_at DESC, id DESC`, where the API's `received_at` is the stored
  `events.created_at`. The cursor is URL-safe base64 of the last row's
  `(received_at, id)` pair. The endpoint fetches `limit + 1`, caps the page at
  `100`, and returns `next_cursor` plus `has_more`. Inserts during pagination
  cannot shift or duplicate a row already returned.
- **Filters**: `source_id`, `event_type`, `status`, `received_after`,
  `received_before`, and `delivery_status`. `delivery_status` uses an
  `EXISTS` subquery, so an event is returned once even when several deliveries
  match. An inverted time range returns `400 invalid_time_range`; a malformed
  cursor returns `400 invalid_cursor`.
- **Event detail** (`GET /v1/events/{event_id}`): event metadata, full stored
  payload, bounded payload preview, raw-body size, delivery summaries,
  destination names, retry-budget and stored-attempt counts, replay lineage,
  and each delivery's dead-letter state and reason. List responses never
  include the full payload; previews are capped by
  `HOCWACHT_EVENT_PAYLOAD_PREVIEW_BYTES` (default `512`).
  `GET /v1/events/{event_id}/deliveries` returns the same delivery summaries
  on their own.
- **Replay** (`POST /v1/events/{event_id}/replay`): requires `replay:execute`
  and a single `destination_id`. Replaying one destination at a time is
  deliberate: replay-all can create a delivery storm. The request creates a
  new `delivery_mode = replay` delivery with `replay_of_delivery_id` pointing
  at the live delivery, writes a `delivery.scheduled` outbox row, and audits
  `event.replayed`. The original event and live delivery are untouched.
  Soft-deleted destinations return `404`; replay never silently re-enables
  them.
- **Replay idempotency**: send `Idempotency-Key`. A repeated request with the
  same key and parameters returns the original replay delivery with `200`
  instead of creating another one. Reusing the key with different parameters
  returns `409`. The unique `(org_id, idempotency_key)` constraint is the
  final guard against concurrent double-clicks.
- **Test mode** (`POST /v1/events/{event_id}/test`): creates a
  `delivery_mode = test` delivery but never a live delivery. The worker
  validates the stored event and destination, records an attempt with
  `outcome = test`, and marks the delivery `delivered` **without making an
  outbound HTTP request**. This tests the stored payload and routing context
  with zero production side effects. The request audits
  `event.test_delivery_requested`.
- **Permissions and tenancy**: event reads use `read`; replay and test use
  `replay:execute`. Cross-organization event, delivery-history, and replay
  access returns `404`.

Event inspection and replay permissions:

| Operation | Permission |
| --- | --- |
| List/get events and their delivery history | `read` |
| Replay an event or request a test delivery | `replay:execute` |

### Feature 8 — Object storage for large payloads

Large webhook payloads are written to SeaweedFS (or any S3-compatible store).
Postgres keeps only metadata and a bounded preview, so list and detail responses
stay small while replay and raw download still return the exact received bytes.

- **Schema** (`alembic/versions/000007_payload_storage.py`):
  - `events.payload_storage_type` — `inline`, `object`, or `purged`.
  - `events.payload_object_key`, `events.payload_checksum`,
    `events.payload_size_bytes` — object location, SHA-256 of the raw bytes, and
    received size.
  - `organizations.payload_retention_days` — nullable per-tenant retention
    override; `NULL` uses the global default and `0` disables purging.
  - `ix_events_org_id_payload_storage_type_created_at` backs retention scans.
- **Threshold**: payloads `> HOCWACHT_PAYLOAD_OBJECT_THRESHOLD_BYTES`
  (default `65536`) are object-backed; smaller payloads stay inline with the
  full parsed JSON in `events.payload`.
- **Immutability**: object keys are
  `hocwacht/{org_id}/{yyyy}/{mm}/{dd}/{event_id}.json`, derived from the event
  ID and `events.created_at`, so an event's original bytes are never
  overwritten. Replay reads the object; it never rewrites it.
- **Ingestion** uploads before commit. On upload failure the request returns
  `503 storage_unavailable`, the event is not committed, and the idempotency
  claim is released so the provider can retry. If the transaction later fails,
  the just-uploaded object is deleted on a best-effort basis; a crash between
  upload and commit leaves an orphan that retention reconciles.
- **Previews**: object-backed events store a UTF-8-safe preview capped by
  `HOCWACHT_EVENT_PAYLOAD_PREVIEW_BYTES` and set `raw_body = b""`. Routing still
  evaluates the full parsed payload before it is truncated.
- **Replay**: the delivery executor reads the stored object, verifies its
  SHA-256 against `payload_checksum`, and sends those exact bytes. A missing,
  corrupt, or purged payload is dead-lettered as poison instead of sending bad
  data.
- **Payload metadata** (`GET /v1/events/{event_id}/payload`): returns storage
  type, size, checksum, object key, preview, and `downloadable`. Inline events
  also include the parsed `payload`; object-backed and purged events do not.
- **Download** (`GET /v1/events/{event_id}/payload/download`): checks tenant
  authorization first, then returns a short-lived link
  (`HOCWACHT_PAYLOAD_DOWNLOAD_TTL_SECONDS`, default `60`). In the default
  `stream` mode the URL is `/v1/events/{id}/payload/content?token=...` and the
  API streams the object after validating an HMAC capability token.
  `HOCWACHT_PAYLOAD_DOWNLOAD_MODE=presigned` instead signs a direct S3 URL. The
  streaming default exists because **SeaweedFS does not enforce presigned URL
  expiry**; use presigning only with a store that does. Inline events return
  `404`; purged events return `410 payload_unavailable`; cross-org access
  returns `404`.
- **Retention**: the `hocwacht.purge_payloads` Beat task runs every
  `HOCWACHT_PAYLOAD_RETENTION_INTERVAL_SECONDS` (default one day). It uses each
  organization's retention window, deletes only that org's expired objects,
  marks the events `purged` (keeping preview, checksum, and size), and removes
  unreferenced objects older than `HOCWACHT_PAYLOAD_ORPHAN_GRACE_SECONDS`.
- **Local tests**: `LocalFSBackend` stores payloads under a temporary directory,
  so the whole suite runs without SeaweedFS. The Docker bucket bootstrap uses
  `weed shell` (`s3.bucket.create`) instead of an S3 PUT.
- **Backends**: `S3Backend` (boto3, path-style SigV4) and `LocalFSBackend`.
  `HOCWACHT_PAYLOAD_STORAGE_BACKEND=local` selects the filesystem backend.
  `HOCWACHT_S3_PUBLIC_ENDPOINT_URL` signs presigned URLs for an externally
  reachable host while uploads and reads keep using the internal endpoint.

Payload storage permissions:

| Operation | Permission |
| --- | --- |
| Read payload metadata | `read` |
| Create a download link or stream the payload | `read` |

### Feature 9 — Search, audit API, live stream, and metrics

Operators can now find events by text, page through the tenant's audit history,
watch delivery transitions live, and scrape Prometheus metrics. Postgres remains
the source of truth throughout.

- **Search index** (`alembic/versions/000008_search.py`): adds
  `events.search_vector`, a generated stored `tsvector`, plus the GIN index
  `ix_events_search_vector`. The indexed text is a bounded allowlist:
  `event_type`, `external_event_id`, and descriptive payload fields such as
  `title`, `description`, `message`, `summary`, `name`, `action`, `status`,
  `type`, plus `data.*`, `issue.*`, `pull_request.*`, and
  `repository.full_name`. Each value is length-capped. Raw headers, raw bodies,
  and credential-like fields are never indexed. The expression lives in
  `hocwacht/services/search/vector.py`; the migration freezes its own copy so
  historical migrations stay stable.
- **Search** (`GET /v1/events?q=...`): runs
  `search_vector @@ websearch_to_tsquery('simple', q)` and composes with every
  existing event filter and the keyset cursor. Postgres is the initial backend;
  an Elasticsearch adapter can be added later without changing the API as long
  as Postgres stays authoritative.
- **Audit history** (`GET /v1/audit-logs`): tenant-isolated, ordered by
  `created_at DESC, id DESC`, with an opaque keyset `next_cursor`. Filters:
  `action`, `resource_type`, `resource_id`, `actor_type`, `created_after`, and
  `created_before`. A cross-tenant resource ID simply returns no rows.
- **Live stream** (`GET /v1/stream/events`): Server-Sent Events on the
  per-organization Redis Pub/Sub channel `hocwacht:stream:{org_id}`. The channel
  is derived from the authenticated organization, never from request input, so
  cross-org subscription is impossible. `event.received`, `delivery.queued`,
  `delivery.succeeded`, `delivery.failed`, and `delivery.dead_lettered` are
  published after the relevant transaction commits. Publish failures are logged
  and swallowed so a Redis hiccup never fails ingestion or delivery.
- **Stream auth**: `EventSource` cannot send an `Authorization` header, so
  `POST /v1/stream/token` mints an HMAC token scoped to one organization and
  expiring after `HOCWACHT_STREAM_TOKEN_TTL_SECONDS` (default `60`). The SSE
  endpoint accepts either that token in `?token=` or a normal bearer API key. It
  is never open.
- **Backpressure**: each connection has one reader task and one bounded
  `asyncio.Queue` (`HOCWACHT_STREAM_QUEUE_SIZE`, default `100`). A slow client
  loses messages rather than growing memory, and receives an explicit
  `stream.dropped` notice. A comment heartbeat is sent every
  `HOCWACHT_STREAM_HEARTBEAT_SECONDS` (default `15`) to keep proxies open. The
  endpoint resolves auth before starting the response and closes its DB session,
  so no database connection is held for the stream's lifetime.
- **Metrics** (`GET /metrics`): Prometheus text exposition, unauthenticated and
  outside `/v1`. Exposes `hocwacht_webhooks_received_total`,
  `hocwacht_deliveries_total`, `hocwacht_delivery_duration_seconds`,
  `hocwacht_retry_queue_depth`, and `hocwacht_dead_letter_total`. Labels are
  deliberately low-cardinality (provider/status, outcome/mode, reason); event
  IDs, delivery IDs, and raw destination URLs are never used as labels.
  `HOCWACHT_METRICS_ENABLED=false` makes the endpoint return `404`.

Feature 9 permissions:

| Operation | Permission |
| --- | --- |
| Search events | `read` |
| List audit history | `read` |
| Mint a stream token or subscribe to the live stream | `read` |
| Scrape `/metrics` | none (not authenticated) |

### Feature 10 — Hardening, scaling, CI, and operations

Feature 10 turns a working system into one that can be measured, load-shed, and
operated. It also fixed the first real scaling bug found by benchmarking.

- **Coverage gate** (`.coveragerc`, `requirements-dev.txt`): `pytest-cov` with
  `fail_under = 80` over `hocwacht/core` and `hocwacht/services`. The suite is
  **414 tests** at **91.50 %** coverage; CI fails below the gate instead of
  printing a number nobody reads.
- **Committed OpenAPI contract** (`docs/openapi.json`,
  `scripts/export_openapi.py`, `scripts/check_openapi_compat.py`): the exported
  spec is committed and regenerated by `scripts/export_openapi.py`. CI exports
  the current schema, fails if it differs from the committed file, and runs a
  structural compatibility checker against the previous release. The checker
  resolves `$ref` against the correct spec and flags removed responses,
  removed/required-added properties, type changes, and narrowed enums.
- **Real error envelopes** (`hocwacht/schemas/errors.py`, `hocwacht/main.py`):
  the app installs one `ErrorEnvelope` for 4xx/5xx responses and a
  `ValidationErrorEnvelope` for `422`. `_install_error_envelopes` rewrites the
  generated schema so `/openapi.json` describes what clients actually receive
  instead of FastAPI's default `HTTPValidationError`.
- **Contract tests** (`tests/integration/test_openapi_contract.py`): validate
  representative live responses against the committed document with
  `jsonschema`, and assert the running app's schema is byte-identical to
  `docs/openapi.json`.
- **Backpressure** (`hocwacht/core/backpressure.py`): each API process admits a
  bounded number of in-flight ingestions (`HOCWACHT_INGEST_MAX_INFLIGHT`,
  default `100`). At the limit the request is shed with `429` and `Retry-After`
  (`HOCWACHT_INGEST_RETRY_AFTER_SECONDS`, default `5`) instead of queueing
  forever. Metrics expose `hocwacht_ingest_inflight` and
  `hocwacht_ingest_rejected_total`. The guard is per process by design; durable
  backlog is visible through outbox/retry/dead-letter metrics.
- **Performance migration** (`alembic/versions/000009_performance_indexes.py`):
  composite indexes for the hot read paths:
  `(org_id, created_at, id)` on audit logs, `(org_id, event_type, created_at)`
  on events, and `(org_id, event_id, created_at)` on deliveries. Numbering is
  `000009` because `000008` is search. Partitioning is deliberately deferred;
  the migration documents why.
- **Dispatcher scaling fix** (`hocwacht/services/delivery/outbox_dispatcher.py`,
  `hocwacht/workers/celery_app.py`): the original Beat schedule dispatched at
  most one 100-row outbox page every 5 seconds, a hard ~20 deliveries/s ceiling
  that extra workers could not lift. Beat now ticks every
  `HOCWACHT_OUTBOX_DISPATCH_INTERVAL_SECONDS` (default `1`) and
  `dispatch_backlog` pages until the outbox is empty, bounded by
  `HOCWACHT_OUTBOX_MAX_BATCHES_PER_RUN`. See `docs/benchmarks.md`.
- **Load testing** (`scripts/load_test.py`, `/latency/<ms>` in
  `scripts/mock_destination.py`): reproducible runs report ingestion
  p50/p95/p99, end-to-end delivery latency, worker throughput, outbox/open
  delivery depth, and observed Postgres connections. `docs/benchmarks.md` has
  before/after and 1-vs-4-worker numbers.
- **Production image** (`Dockerfile`): multi-stage build, dependencies installed
  into a virtualenv, runtime runs as the unprivileged `hocwacht` user
  (uid/gid `10001`), `curl`-based healthcheck, no build tools in the runtime
  layer, and a non-reloading `uvicorn` entrypoint.
- **Production compose** (`docker-compose.prod.yml`, `.env.prod.example`): no
  source bind mounts, no `--reload`, Postgres/Redis/SeaweedFS publish **no host
  ports** (Redis requires a password), one-shot `migrate` service that API,
  worker, and beat wait on, restart policies, healthchecks, graceful stop
  periods, and small per-role DB pools so scaling does not exhaust connections.
- **Runbook** (`docs/runbook.md`): first-five-minutes checks, dead-letter
  spikes, queue backlog, destination and S3 outages, secret rotation, failed
  migrations, worker scaling, and backups.
- **Twelve-factor checklist** (`docs/twelve-factor.md`): each factor with the
  evidence in this repository, plus the deliberate exceptions (one-shot
  migrations, manual encryption-key rotation, no partitioning yet, per-process
  backpressure).
- **Backup/restore drill** (`scripts/backup_restore_drill.sh`): `pg_dump` →
  restore into a fresh database → per-table row-count and Alembic-revision
  comparison → drop the scratch database. Run once locally and in CI.

Performance summary (4 workers, offered 80 req/s, 100 ms destination):

| Metric | Before dispatcher fix | After |
| --- | ---: | ---: |
| Worker throughput | 20.02 deliveries/s | **40.8 deliveries/s** |
| End-to-end p50 | 30 682 ms | **1 926 ms** |
| Max outbox depth | 1354 | 102 |
| Open deliveries after drain | 144 | **0** |

Full tables and the 1-vs-4-worker comparison are in `docs/benchmarks.md`.

### Continuous integration

`.github/workflows/ci.yml` runs on every push and pull request:

| Job | Purpose |
| --- | --- |
| `lint` | Ruff check + format check over `hocwacht`, `tests`, `alembic`, and `scripts` (pinned version for local/CI parity). |
| `typecheck` | Repository-wide `mypy` using `mypy.ini` (currently clean across 150 files). |
| `openapi` | Exports the current spec, fails on drift against `docs/openapi.json`, and fails on breaking changes versus the committed baseline. |
| `migration` | Round-trips the latest revision on a PostgreSQL 16 service (`upgrade head` → `alembic check` → `downgrade 000008` → `upgrade head`). |
| `build` | Builds the multi-stage production image and validates `docker-compose.prod.yml` with `.env.prod.example`. |
| `test` | Pytest on Python 3.14 against PostgreSQL 16 with the coverage gate (`fail_under = 80`). |
| `docker-smoke` | Boots the Compose stack, runs the Feature 3–9 smoke scripts, scales workers to four and back, runs the backup/restore drill, and asserts readiness flips to `503` (liveness stays `200`) while Redis is stopped. |

Each job runs on a clean clone with no external network beyond package
installation. Tests use a real Postgres/Redis but replace S3 with a local
filesystem backend.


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
`createbucket-seaweed` creates the payload bucket with `weed shell`.
`docker compose ps` shows their exit status.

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
`HOCWACHT_SSRF_ALLOW_HOSTS` (comma-separated allowlist),
`HOCWACHT_WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS` (default `300`),
`HOCWACHT_EVENT_PAYLOAD_PREVIEW_BYTES` (default `512`),
`HOCWACHT_ROUTING_RULES_CACHE_TTL_SECONDS` (default `30`),
`HOCWACHT_OUTBOX_BATCH_SIZE` (default `100`),
`HOCWACHT_DELIVERY_BASE_DELAY_SECONDS` (default `2`),
`HOCWACHT_DELIVERY_MAX_DELAY_SECONDS` (default `300`),
`HOCWACHT_DELIVERY_JITTER` (default `true`),
`HOCWACHT_DELIVERY_RESPONSE_BODY_LIMIT_BYTES` (default `2048`),
`HOCWACHT_DELIVERY_SCAN_INTERVAL_SECONDS` (default `10`),
`HOCWACHT_DELIVERY_SCAN_BATCH_SIZE` (default `100`),
`HOCWACHT_DELIVERY_LOCK_TIMEOUT_SECONDS` (default `300`), and
`HOCWACHT_DELIVERY_QUEUE_LEASE_SECONDS` (default `60`). See `.env.example` for
the full set.

Payload storage adds `HOCWACHT_S3_PUBLIC_ENDPOINT_URL` (optional),
`HOCWACHT_PAYLOAD_STORAGE_BACKEND` (`s3` or `local`),
`HOCWACHT_PAYLOAD_LOCAL_PATH`, `HOCWACHT_PAYLOAD_STORAGE_TIMEOUT_SECONDS`
(default `10`), `HOCWACHT_PAYLOAD_OBJECT_THRESHOLD_BYTES` (default `65536`),
`HOCWACHT_PAYLOAD_DOWNLOAD_MODE` (`stream` or `presigned`),
`HOCWACHT_PAYLOAD_DOWNLOAD_TTL_SECONDS` (default `60`),
`HOCWACHT_PAYLOAD_RETENTION_DAYS` (default `30`; `0` disables),
`HOCWACHT_PAYLOAD_ORPHAN_GRACE_SECONDS` (default `3600`),
`HOCWACHT_PAYLOAD_RETENTION_BATCH_SIZE` (default `200`), and
`HOCWACHT_PAYLOAD_RETENTION_INTERVAL_SECONDS` (default `86400`).

Feature 9 adds `HOCWACHT_STREAM_HEARTBEAT_SECONDS` (default `15`),
`HOCWACHT_STREAM_QUEUE_SIZE` (default `100`),
`HOCWACHT_STREAM_TOKEN_TTL_SECONDS` (default `60`), and
`HOCWACHT_METRICS_ENABLED` (default `true`).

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
| `GET` | `/metrics` | Prometheus metrics. Unauthenticated and outside `/v1`; `404` when disabled. |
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
| `GET` | `/v1/events` | List events with keyset pagination and filters. |
| `GET` | `/v1/events/{event_id}` | Get event metadata, payload preview, delivery summaries, attempts, and dead-letter state. |
| `GET` | `/v1/events/{event_id}/deliveries` | List an event's delivery history. |
| `POST` | `/v1/events/{event_id}/replay` | Replay an event to one destination; supports `Idempotency-Key` and requires `replay:execute`. |
| `POST` | `/v1/events/{event_id}/test` | Create a test delivery without contacting the destination; requires `replay:execute`. |
| `GET` | `/v1/events/{event_id}/payload` | Describe payload storage; inline events include the parsed payload. |
| `GET` | `/v1/events/{event_id}/payload/download` | Authorize and return a short-lived payload download link. |
| `GET` | `/v1/events/{event_id}/payload/content` | Stream a stored payload using the signed capability token. |
| `POST` | `/v1/routing-rules` | Create a rule that maps matching events to one destination; requires `rules:manage`. |
| `GET` | `/v1/routing-rules` | List the caller's organization's rules ordered by priority. |
| `GET` | `/v1/routing-rules/{rule_id}` | Get a rule. Returns an `ETag` version. |
| `PATCH` | `/v1/routing-rules/{rule_id}` | Update a rule. Requires `If-Match`; `428` when missing, `412` when stale. |
| `DELETE` | `/v1/routing-rules/{rule_id}` | Soft-delete and disable a rule. Returns `204`; requires `rules:manage`. |
| `GET` | `/v1/deliveries/{delivery_id}` | Get a delivery's state, attempts, next retry, and last error. |
| `GET` | `/v1/deliveries/{delivery_id}/attempts` | List every attempt for a delivery in attempt order. |
| `GET` | `/v1/dead-letter` | List dead-letter entries in the caller's organization. |
| `GET` | `/v1/dead-letter/{entry_id}` | Get a dead-letter entry. |
| `POST` | `/v1/dead-letter/{entry_id}/retry` | Reset and requeue a dead-lettered delivery; requires `replay:execute`. |
| `DELETE` | `/v1/dead-letter/{entry_id}` | Dismiss a dead-letter entry without retrying; returns `204` and requires `config:delete`. |
| `GET` | `/v1/audit-logs` | List the caller's organization's audit history with filters and keyset pagination. |
| `POST` | `/v1/stream/token` | Mint a short-lived, org-scoped token for query-string SSE authentication. |
| `GET` | `/v1/stream/events` | Stream live event and delivery transitions as Server-Sent Events. Accepts a bearer key or `?token=`. |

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
# Full suite with the coverage gate (core + services must stay >= 80%).
.venv/bin/pytest -q tests --cov --cov-report=term-missing

.venv/bin/ruff check hocwacht tests alembic scripts
.venv/bin/ruff format --check hocwacht tests alembic scripts
.venv/bin/mypy

# OpenAPI drift and backward-compatibility check.
.venv/bin/python scripts/export_openapi.py
.venv/bin/python scripts/check_openapi_compat.py \
  --baseline docs/openapi.json --current docs/openapi.json

# Backup/restore drill (requires a reachable Postgres).
PGPASSWORD=postgres bash scripts/backup_restore_drill.sh
```

Load test:

```bash
.venv/bin/python scripts/load_test.py \
  --api-key "$HOCWACHT_LOAD_API_KEY" \
  --duration 30 --concurrency 20 --rate 40 \
  --destination-url http://mock-destination:8080/latency/100
```

Results and methodology are in `docs/benchmarks.md`.

The Docker smoke suite includes a deterministic mock destination. Start it
alongside the stack:

```bash
docker compose --profile smoke up -d --build
docker compose exec api python scripts/bootstrap_org.py \
  --org-name "Smoke" --org-slug smoke --email smoke@example.test
python3 scripts/smoke_feature6.py "$HOCWACHT_API_KEY"
python3 scripts/smoke_feature7.py "$HOCWACHT_API_KEY"
python3 scripts/smoke_feature8.py "$HOCWACHT_API_KEY"
python3 scripts/smoke_feature9.py "$HOCWACHT_API_KEY"
```

`mock-destination` serves `/success`, `/retry-then-success`, `/permanent`,
`/always-503`, and `/slow`. The API and worker must allow the host through
`HOCWACHT_SSRF_ALLOW_HOSTS=mock-destination` (the CI `.env` sets this).

Notable test coverage (414 tests, 91.50 % line coverage over `core/` + `services/`):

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
- `tests/unit/test_routing_rule_evaluator.py` — table-driven coverage of every
  condition operator, event-type globs, source filters, disabled and malformed
  rules, AND-combined conditions, dotted paths, priority order, and
  `stop_on_match`.
- `tests/unit/test_rule_cache.py` — per-org/source cache keys, cache hits
  skipping PostgreSQL, TTL on miss, org-scoped invalidation, and fail-open
  behaviour when Redis is unavailable.
- `tests/integration/test_routing_rules_api.py` — rule CRUD, ETag
  `428`/`412`/`400`, version bumps, soft delete, condition validation,
  cross-org source/destination rejection (`422`), permissions, audit rows, and
  organization scoping.
- `tests/integration/test_deliveries_api.py` — two-rule fan-out, duplicate
  destination collapse, `stop_on_match` and priority, disabled rules, source
  filters, payload conditions, live-delivery uniqueness (and replay exemption),
  outbox enqueue/dispatch/backoff/crash re-enqueue, bad-rule isolation, and
  routing-error isolation from event storage.
- `tests/unit/test_retry_policy.py` — fixed/exponential/none policies, delay
  caps, full jitter, injectable randomness and clock, and attempt validation.
- `tests/unit/test_failure_classification.py` — 2xx success, `408`/`429`/`5xx`
  retryable, other `4xx` permanent, timeouts/connection errors retryable, and
  poison never retried.
- `tests/unit/test_worker_config.py` — late acknowledgement, rejected lost
  tasks, prefetch of one, graceful shutdown window, and both Beat schedules.
- `tests/integration/test_delivery_execution.py` — 500→500→200 success,
  permanent 400 failure without retry, exhausted retries → dead-letter, timeout
  classification, response-body cap, decrypted headers, live/stale claims,
  fixed retry delay, disabled retries, scanner due-row leasing and stale
  reclaim, concurrent `SKIP LOCKED` scanners, and unique attempt numbers.
- `tests/integration/test_dead_letter_api.py` — delivery and ordered-attempt
  reads, dead-letter list/get, retry through the outbox, dismiss, cross-org
  `404`, and role permissions.
- `tests/integration/test_event_replay.py` — keyset pagination while new events
  arrive, every list filter, cursor and time-range validation, bounded payload
  previews, event detail with attempts and dead-letter state, cross-org `404`,
  replay lineage, original-event immutability, replay idempotency and key
  conflicts, disabled destinations, test-mode network isolation, and role
  permissions.
- `tests/unit/test_payload_storage.py` and
  `tests/integration/test_payload_storage.py` — payload storage type selection,
  download-token signing/expiry, object metadata, streamed download, and
  retention.
- `tests/unit/test_stream.py` — org-scoped channel names, stream-token
  round-trip/expiry/tamper rejection, SSE framing, heartbeat, bounded-queue
  drops, and immediate teardown for disconnected clients.
- `tests/integration/test_event_search.py` — search by event type, external ID,
  and allowlisted payload text, tenant isolation, secret fields not indexed,
  composition with filters, and keyset pagination.
- `tests/integration/test_audit_api.py` — tenant isolation, every filter,
  keyset pagination, invalid cursor, inverted time range, and authentication.
- `tests/integration/test_stream_api.py` — token minting and verification,
  bearer-key SSE, heartbeat, and proof that a token for one org never receives
  another org's messages.
- `tests/integration/test_stream_publishing.py` — `event.received`,
  `delivery.queued`, `delivery.succeeded`, `delivery.failed`, and
  `delivery.dead_lettered` published on the org channel after commit.
- `tests/integration/test_metrics.py` — metric families are exposed, ingestion
  and delivery outcomes move the counters, dead letters and retry depth are
  recorded, event IDs never become labels, and metrics can be disabled.
- `tests/unit/test_backpressure.py` and
  `tests/integration/test_backpressure.py` — the admission guard admits up to
  its limit, rejects with `429` + `Retry-After`, releases slots on success and
  failure, and never leaks capacity under concurrency.
- `tests/integration/test_openapi_contract.py` — running schema equals the
  committed `docs/openapi.json`, and live health/principal/CRUD/ingestion/error
  responses validate against the committed schemas.
- `tests/unit/test_outbox_dispatch.py` — the dispatcher drains multiple full
  pages, stops on a short page or empty outbox, and respects the per-run batch
  cap (the bug behind the ~20 deliveries/s ceiling).
- `tests/unit/test_worker_config.py` also asserts the configurable outbox
  cadence and retry schedules are wired.

---

## Repository layout

```text
hocwacht/
  api/            # dependencies, authentication, versioned routers/endpoints
  core/           # config, logging, request context, security, policy, encryption, signatures, SSRF, ETag, exceptions
  db/             # SQLAlchemy base, metadata, mixins, engine/session factory
  models/         # organizations, users, API keys, audit logs, sources, destinations, events, routing rules, deliveries, delivery attempts, dead-letter entries, replay requests, outbox
  repositories/   # tenant-scoped database queries
  schemas/        # request/response models
  services/       # audit, tenancy, sources, destinations, ingestion, routing, delivery, replay, search, stream
  utils/          # shared time, cursor, and helper modules
  workers/        # Celery application and tasks (outbox dispatcher, retry scanner, delivery executor)
  main.py         # create_app(), lifespan, entrypoint
alembic/          # migrations (000001_tenancy … 000008_search, 000009_performance_indexes)
database/         # SQL schema and seeds
docs/             # OpenAPI spec, Swagger UI page, ERD, runbook, twelve-factor, benchmarks
scripts/          # bootstrap_org.py, export_openapi.py, check_openapi_compat.py, load_test.py, backup_restore_drill.sh, mock_destination.py, smoke_feature3.py … smoke_feature9.py
tests/            # unit and integration tests
.github/workflows/ci.yml
Dockerfile
docker-compose.yml
docker-compose.prod.yml
.env.prod.example
mypy.ini
.coveragerc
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
- `alembic/versions/000004_routing_outbox.py` — `routing_rules`, `deliveries`,
  and `outbox_events`. Rules are indexed on `(org_id, enabled, priority)`;
  deliveries have a partial unique index on `(event_id, destination_id) WHERE
  delivery_mode = 'live'`; the outbox has a unique
  `(aggregate_type, aggregate_id, event_type)` constraint and a
  `(status, available_at)` index for the dispatcher.
- `alembic/versions/000005_delivery_attempts_dead_letter.py` —
  `delivery_attempts` and `dead_letter_entries`, plus `deliveries.locked_at`
  and the `(status, next_attempt_at)` / `(status, locked_at)` indexes used by
  the retry scanner and stale-claim recovery. Attempt numbers are unique per
  delivery.
- `alembic/versions/000006_event_replay.py` —
  `deliveries.replay_of_delivery_id` for replay lineage and `replay_requests`
  for `(org_id, idempotency_key)` replay idempotency. The request row stores a
  SHA-256 parameter hash and the delivery it created.
- `alembic/versions/000007_payload_storage.py` — payload object metadata
  (`payload_storage_type`, `payload_object_key`, `payload_checksum`,
  `payload_size_bytes`), `organizations.payload_retention_days`, and the
  retention scan index.
- `alembic/versions/000008_search.py` — `events.search_vector`, a generated
  stored `tsvector` over `event_type`, `external_event_id`, and an allowlist of
  descriptive payload fields, plus the GIN index `ix_events_search_vector`.
- `alembic/versions/000009_performance_indexes.py` — composite indexes for the
  hot read paths: `(org_id, created_at, id)` on `audit_logs`,
  `(org_id, event_type, created_at)` on `events`, and
  `(org_id, event_id, created_at)` on `deliveries`. Downgrade drops only the
  indexes. Partitioning is deferred; the migration documents the trade-off.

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

- **Signing outbound deliveries**: outbound requests currently send Hocwacht
  identity headers but are not cryptographically signed for the destination.
- **Organization-wide delivery listing**: deliveries are fetched by ID or by
  event; an org-wide delivery list with filters is not exposed yet.
