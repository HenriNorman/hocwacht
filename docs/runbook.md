# Hocwacht runbook

Operational procedures for the production-shaped stack
(`docker-compose.prod.yml`). Commands assume:

```bash
export COMPOSE="docker compose --env-file .env.prod -f docker-compose.prod.yml"
```

## First five minutes

1. **Is the API alive?**
   ```bash
   curl -fsS http://127.0.0.1:8000/health
   curl -fsS http://127.0.0.1:8000/health/ready
   ```
   `/health` is liveness only. `/health/ready` returns `503` when Postgres,
   Redis, or S3 is unreachable and names the failing dependency.
2. **What changed?** `$COMPOSE ps`, `$COMPOSE logs --tail=200 api worker beat`.
3. **Is it load or a dependency?** Check
   `hocwacht_ingest_inflight`, `hocwacht_ingest_rejected_total`,
   `hocwacht_retry_queue_depth`, `hocwacht_dead_letter_total`, and delivery
   duration at `http://127.0.0.1:8000/metrics`.
4. **Recent deploys or migrations?**
   ```bash
   $COMPOSE ps migrate
   $COMPOSE logs migrate
   $COMPOSE exec postgres psql -U "$HOCWACHT_POSTGRES_USER" \
     -d "$HOCWACHT_POSTGRES_DB" -c 'SELECT * FROM alembic_version;'
   ```

Never run migrations from every API replica. The `migrate` service runs once;
API, worker, and beat wait for it with `condition: service_completed_successfully`.

## Dead-letter spike

**Symptoms:** `hocwacht_dead_letter_total` rises, `GET /v1/dead-letter` grows,
delivery attempts show repeated terminal failures.

**Diagnose:**

```sql
SELECT reason, count(*)
FROM dead_letter_entries
GROUP BY reason
ORDER BY count(*) DESC;

SELECT d.id, d.status, d.attempts, d.last_error, dst.url
FROM dead_letter_entries dl
JOIN deliveries d ON d.id = dl.delivery_id
JOIN destinations dst ON dst.id = d.destination_id
ORDER BY dl.created_at DESC
LIMIT 20;
```

Common causes: destination returns `4xx` (permanent), DNS/TLS failure, the
destination is down long enough to exhaust attempts, or a routing rule sends
traffic to the wrong URL.

**Respond:**

1. Fix the destination or routing rule first. Do not requeue into a broken
   target.
2. If a rule is wrong, disable it (`DELETE /v1/routing-rules/{id}` is a
   soft-disable) before retrying.
3. Requeue individual entries with
   `POST /v1/dead-letter/{entry_id}/retry`. This resets the delivery and writes
   a durable outbox row.
4. If the spike is expected (destination maintenance), pause live traffic at
   the source or disable the rule, then replay after recovery.
5. Record the reason and the remediation window in the incident notes.

## Queue backlog

**Symptoms:** ingestion stays fast but deliveries lag. Workers are saturated.
`hocwacht_retry_queue_depth` > 0 or outbox pending rows accumulate.

**Diagnose:**

```sql
SELECT status, count(*) FROM outbox_events GROUP BY status;
SELECT status, count(*) FROM deliveries GROUP BY status;
```

```bash
$COMPOSE exec redis redis-cli -a "$HOCWACHT_REDIS_PASSWORD" LLEN celery
```

Compare worker throughput from `scripts/load_test.py` or the
`hocwacht_deliveries_total` rate with ingress rate. Check Postgres connections:

```sql
SELECT state, count(*) FROM pg_stat_activity GROUP BY state;
SHOW max_connections;
```

**Respond:**

1. Scale workers horizontally:
   ```bash
   $COMPOSE up -d --scale worker=4
   ```
   Each worker runs `HOCWACHT_WORKER_CONCURRENCY` processes and a small DB pool
   (`HOCWACHT_WORKER_DB_POOL_SIZE` + overflow). Do the arithmetic before
   scaling: `replicas × concurrency × (pool + overflow) + API + beat` must stay
   below Postgres `max_connections` with headroom.
2. If one destination is slow, lower its `timeout_seconds` or raise its
   `rate_limit_per_minute` so it does not monopolise workers.
3. Shed at the edge rather than collapse. Ingestion caps in-flight work per API
   process and returns `429` with `Retry-After`:
   `HOCWACHT_INGEST_MAX_INFLIGHT`, `HOCWACHT_INGEST_RETRY_AFTER_SECONDS`.
4. If outbox rows are stuck at `pending`, check beat is running and that the
   outbox dispatcher is scheduled. Never delete outbox rows by hand; that loses
   deliveries.

## Destination outage

**Symptoms:** retryable failures (`5xx`, timeouts), growing retry queue,
eventually dead letters.

**Respond:**

1. Confirm scope: one destination or all? Check `last_error` and the
   destination URL.
2. Disable affected routing rules to stop creating new deliveries. Existing
   deliveries keep retrying with exponential backoff and jitter; they dead-letter
   when `max_attempts` is exhausted.
3. Keep the API accepting webhooks if the event store is healthy; retries are
   durable. Do not disable ingestion just because one destination is down.
4. During long maintenance, increase `max_attempts`/backoff only for that
   destination (PATCH) or disable the rule and replay later.
5. After recovery, requeue dead letters through the API and watch
   `hocwacht_deliveries_total{status="delivered"}`.

## Secret rotation

### Source signing secret

1. `POST /v1/sources/{source_id}/rotate-secret` returns the new secret once.
2. Update the sender before its next request. In-flight requests signed with
   the old secret fail with `401` immediately: the source stores one active
   secret, not a grace-period list.
3. Audit `source.secret_rotated` records the actor and request ID.

### API keys

1. `POST /v1/api-keys` to mint a replacement.
2. Deploy the new key to the client.
3. `DELETE /v1/api-keys/{key_id}` to revoke the old key. Revocation is
   immediate and the audit log records it.

### Application secret / encryption key

- `HOCWACHT_SECRET_KEY` signs stream and payload-download tokens. Rotating it
  invalidates all outstanding tokens; plan a maintenance window. There is no
  dual-key overlap.
- `HOCWACHT_ENCRYPTION_KEY` encrypts destination headers and source signing
  secrets at rest. Rotating it requires re-encrypting existing rows with the new
  key; do **not** change it in place. Treat it as a long-lived key and protect
  it like a database credential.

## S3 / SeaweedFS outage

**Symptoms:** `/health/ready` returns `503` naming `s3`; large payload ingestion
fails with `503`; payload downloads fail.

**Respond:**

1. Check SeaweedFS: `$COMPOSE ps seaweedfs` and
   `$COMPOSE logs --tail=200 seaweedfs`.
2. Verify the bucket exists:
   ```bash
   $COMPOSE run --rm createbucket-seaweed
   ```
3. Do not purge Postgres payload metadata. Inline payloads remain readable;
   object-backed events need storage.
4. After recovery, retry failed ingestions from the sender. Webhooks are
   idempotent by `(source_id, external_event_id)` or `Idempotency-Key`, so a
   duplicate is safe.
5. If storage is lost, replay is impossible for object-backed events. Restore
   from the object-store backup if one exists; otherwise surface the data-loss
   window explicitly.

## Failed migration

**Symptoms:** `migrate` exits non-zero; API/worker/beat never start because of
`service_completed_successfully`.

**Respond:**

1. Read the error: `$COMPOSE logs migrate`.
2. Inspect state without changing it:
   ```bash
   $COMPOSE run --rm migrate alembic current
   $COMPOSE run --rm migrate alembic history --verbose | head -40
   ```
3. Take a backup before touching a production schema:
   ```bash
   ./scripts/backup_restore_drill.sh
   ```
4. Prefer a **fix-forward** migration. Add a new revision and deploy it. Do not
   edit an already-applied migration.
5. Downgrade only when the revision has a tested downgrade and no data would be
   lost. Feature 10's `000009_performance_indexes` downgrade drops indexes only.
6. Re-run `$COMPOSE up -d migrate` and confirm
   `SELECT version_num FROM alembic_version;` matches the new head.
7. If the schema is partially applied, restore the backup into a fresh database
   and cut over, then replay webhooks from the sender.

## Scaling workers

```bash
$COMPOSE up -d --scale worker=4
$COMPOSE ps worker
```

Measure before and after with `scripts/load_test.py`. Four workers must improve
delivery throughput without exhausting Postgres connections. If throughput does
not improve, the bottleneck is likely the database, the destination, or pool
sizes, not worker count.

## Backups

Run the drill regularly, not only after an incident:

```bash
./scripts/backup_restore_drill.sh
```

It performs `pg_dump`, restores into a fresh database, verifies every table's
row count and the Alembic revision, then drops the scratch database. Object
storage needs a separate backup policy; the drill covers Postgres only.

## Logs and observability

- API and worker logs are JSON in production (`HOCWACHT_LOG_JSON=true`) and
  include `request_id`/task context.
- Metrics are unauthenticated at `/metrics`; keep them on the private network
  or behind the ingress.
- Useful series: `hocwacht_webhooks_received_total`,
  `hocwacht_ingest_inflight`, `hocwacht_ingest_rejected_total`,
  `hocwacht_deliveries_total`, `hocwacht_delivery_duration_seconds`,
  `hocwacht_retry_queue_depth`, `hocwacht_dead_letter_total`.
