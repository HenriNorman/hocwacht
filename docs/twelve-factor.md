# Twelve-factor checklist

How Hocwacht maps to the twelve-factor app methodology, and where the evidence
lives.

| Factor | Status | Evidence |
| --- | --- | --- |
| **I. Codebase** | ✅ | One Git repository; one deployable image serves API, worker, beat, and migration commands. |
| **II. Dependencies** | ✅ | `requirements.txt` / `requirements-dev.txt`; no implicit system packages beyond `libpq5` and `curl`. Multi-stage image installs into an isolated virtualenv. |
| **III. Config** | ✅ | All runtime configuration is `HOCWACHT_*` environment variables validated by `hocwacht/core/config.py`. `.env.example` (dev) and `.env.prod.example` (prod) document them. No secrets in code. |
| **IV. Backing services** | ✅ | Postgres, Redis, and S3/SeaweedFS are attached resources addressed by URL. Tests can substitute a filesystem storage backend. |
| **V. Build, release, run** | ✅ | Multi-stage `Dockerfile` builds an immutable image. `docker-compose.prod.yml` separates image build, one-shot `migrate`, and long-running API/worker/beat. |
| **VI. Processes** | ✅ | API and worker are stateless; delivery state, dedupe, and the outbox live in Postgres. Tokens are signed, not stored in process memory. |
| **VII. Port binding** | ✅ | The API binds its own port (`uvicorn --host 0.0.0.0 --port 8000`). In production only the API publishes a host port; Postgres/Redis/SeaweedFS stay on the Compose network. |
| **VIII. Concurrency** | ✅ | API replicas are horizontally scalable behind the process admission guard. Workers scale with `docker compose up --scale worker=4`; each worker runs multiple Celery processes. `docs/benchmarks.md` records the measured difference. |
| **IX. Disposability** | ✅ | Graceful shutdown (`--timeout-graceful-shutdown 30`, `stop_grace_period`), durable outbox, retry leases, and idempotent ingestion make process restarts safe. The worker has a bounded DB pool and heartbeat healthcheck. |
| **X. Dev/prod parity** | ✅ | Dev compose is convenient (source mounts, published ports). Prod compose removes source mounts and reload, runs non-root, and keeps backing services private. Same image and same settings model in both. |
| **XI. Logs** | ✅ | Structured JSON logs to stdout/stderr (`HOCWACHT_LOG_JSON=true` in prod) with request/task context. No log files inside the container. |
| **XII. Admin processes** | ✅ | Migrations (`alembic upgrade head`), the backup/restore drill, OpenAPI export, and load tests are one-off commands/services, not baked into request handling. |

## Deliberate exceptions and notes

- **Migrations are one-shot, not per replica.** The `migrate` service runs once
  and API/worker/beat depend on its successful completion. Running migrations
  from every replica would race and is explicitly avoided.
- **Encryption key rotation is not automatic.** Destination headers and source
  signing secrets are encrypted at rest. Rotating the AES key requires a
  re-encryption migration; the key is treated as a long-lived secret. See
  `docs/runbook.md`.
- **Postgres is not partitioned yet.** Feature 10 adds composite indexes for the
  hot read paths. Partitioning is deferred until volume justifies the
  operational cost; the migration documents the decision.
- **Backpressure is per process.** The admission guard needs no shared counter
  and scales with replicas. Cross-process backlog is visible through outbox,
  retry-queue, and dead-letter metrics.
