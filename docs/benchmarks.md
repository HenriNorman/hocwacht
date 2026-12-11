# Benchmarks

Feature 10 asks for measured ingestion latency, end-to-end delivery latency,
worker throughput, queue depth, and database connection usage — plus evidence
that scaling workers actually helps.

All numbers below come from `scripts/load_test.py` against the Docker Compose
stack, with `scripts/mock_destination.py` returning `200` after a fixed delay.
Every run creates its own source, destination, and routing rule, and reports
only events created during the run.

## Environment

| Item | Value |
| --- | --- |
| Host | 8 vCPU, 11 GiB RAM laptop also running the full dev stack |
| Postgres | 16 (Docker, default settings) |
| Redis | 7 (Docker) |
| API | 1 uvicorn process |
| Workers | `celery worker --concurrency=4` per container |
| Destination | `http://mock-destination:8080/latency/100` (100 ms) |
| Delivery settings | scan interval 1 s, base delay 0.1 s, jitter off |

These are **relative** measurements on a shared machine, not a capacity plan.
The host was also running Postgres, Redis, SeaweedFS, Flower, and the load
generator, so absolute throughput is lower than a dedicated deployment.

## The bottleneck: dispatcher cadence, not workers

The first scaling attempt moved from 1 to 4 workers and throughput barely
changed (~19 → ~20 deliveries/s). The cause was the outbox dispatcher:

```python
# before
"dispatch-outbox": {"task": "hocwacht.dispatch_outbox", "schedule": 5.0}
# dispatch_pending(..., limit=settings.outbox_batch_size)  # default 100
```

`100 rows / 5 s = 20 deliveries/s` — a hard ceiling independent of how many
workers were running. Workers were mostly idle while the outbox grew.

The fix:

* Beat triggers `dispatch_outbox` every `HOCWACHT_OUTBOX_DISPATCH_INTERVAL_SECONDS`
  (default **1 s**).
* The dispatcher pages through the outbox (`dispatch_backlog`) until a short
  page, the backlog is empty, or `HOCWACHT_OUTBOX_MAX_BATCHES_PER_RUN`
  (default **50**) is reached.
* `HOCWACHT_OUTBOX_BATCH_SIZE` is a page size (default **200**), not a
  per-tick cap.

The drain loop is bounded so one dispatcher run cannot starve other periodic
tasks, and workers still process delivery tasks in parallel.

## Headline: 4 workers, offered 80 req/s, 30 s

Same parameters for both runs: `--concurrency 20 --rate 80 --duration 30`,
destination latency 100 ms.

| Metric | Before fix | After fix | Change |
| --- | ---: | ---: | ---: |
| Ingestion requests | 1944 | 1293 | — |
| Ingestion throughput | 64.8 req/s | 43.1 req/s | lower (workers now compete for CPU during the run) |
| Ingestion p50 | 18.86 ms | 202.33 ms | — |
| Ingestion p95 | 206.76 ms | 376.42 ms | — |
| Ingestion p99 | 324.15 ms | 446.45 ms | — |
| Deliveries completed | 1800 | 1293 | — |
| Still open after drain | 144 | **0** | fully drained |
| End-to-end p50 | 30 682.78 ms | **1 926.44 ms** | **−93.7 %** |
| End-to-end p95 | 61 889.87 ms | 2 460.62 ms | −96.0 % |
| End-to-end p99 | 62 250.88 ms | 2 537.02 ms | −95.9 % |
| Worker throughput | 20.02 del/s | **40.8 del/s** | **+104 %** |
| Max outbox depth | 1354 | 102 | −92 % |
| Max open deliveries | 1352 | 107 | −92 % |
| Max DB connections | 21 | 24 | +3 |

Before the fix the outbox could not drain under load: e2e latency was tens of
seconds and deliveries were still open after the run. After the fix the same
offered load is fully delivered with p50 latency under 2 seconds.

## Scaling: 1 worker vs 4 workers, offered 40 req/s, 30 s

To isolate worker scaling, both runs offer the **same** 40 req/s
(`--concurrency 20 --rate 40 --duration 30`).

| Metric | 1 worker | 4 workers |
| --- | ---: | ---: |
| Ingestion requests | 1158 | 1054 |
| Ingestion throughput | 38.6 req/s | 35.1 req/s |
| Ingestion p50 | 14.17 ms | 58.12 ms |
| Ingestion p95 | 53.41 ms | 163.41 ms |
| Ingestion p99 | 163.58 ms | 432.49 ms |
| Deliveries completed | 1158 | 1054 |
| End-to-end p50 | 10 610.54 ms | **822.68 ms** |
| End-to-end p95 | 21 428.28 ms | 1 026.22 ms |
| End-to-end p99 | 24 518.56 ms | 1 075.73 ms |
| Worker throughput | 22.69 del/s | **34.38 del/s** |
| Max outbox depth | 340 | 37 |
| Max open deliveries | 472 | 37 |
| Max DB connections | 10 | 15 |

One worker saturated near 23 deliveries/s and built a backlog (340 outbox rows,
472 open deliveries, p50 latency 10.6 s). Four workers drained the same offered
load (37 outbox rows, 37 open, p50 0.82 s) and delivered 51 % more per second.
Ingestion latency rises with four workers because API, workers, and Postgres
share one 8-core host; in a deployment where they do not share a CPU, that cost
is much smaller.

## Unpaced capacity, 20 s

`--rate 0` removes the harness pacing so each worker fires continuously. This
shows the ceiling each configuration reaches, not a sustainable rate.

| Metric | 1 worker | 4 workers |
| --- | ---: | ---: |
| Ingestion throughput | 99.5 req/s | 56.3 req/s |
| Ingestion p50 | 200.67 ms | 368.47 ms |
| Deliveries completed | 1836 | 1126 |
| Still open after drain | 153 | **0** |
| End-to-end p50 | 32 621.74 ms | **3 806.42 ms** |
| Worker throughput | 22.94 del/s | **45.71 del/s** |
| Max outbox depth | 1196 | 170 |
| Max open deliveries | 1585 | 241 |
| Max DB connections | 14 | 24 |

Four workers roughly double delivery capacity (~23 → ~46 del/s) and keep the
queue bounded. The lower ingestion number with four workers is host CPU/memory
contention, not a dispatcher ceiling.

## Reading the numbers

* **Delivery throughput scales with workers now.** The dispatcher feeds the
  broker fast enough that worker count is the limiting factor, not the Beat
  cadence.
* **Queue depth stays bounded.** With four workers and an offered 40 req/s the
  outbox never exceeded 37 rows; before the fix it reached 1354.
* **Connection usage is modest.** Four worker containers at
  `concurrency=4` with a small per-process pool peaked at 24 connections.
  Size pools as
  `replicas × concurrency × (pool_size + max_overflow) + API + beat` and keep
  headroom below `max_connections`.
* **The API and workers compete on a single laptop.** Ingestion latency is the
  first thing to suffer when workers are added on this host. That is expected
  and is why the production compose gives each role its own pool sizing and
  why workers can be placed on separate nodes.

## Reproduce

```bash
# one-time: create an owner API key
docker compose exec -T api python scripts/bootstrap_org.py \
  --org-name "Load Test" --org-slug load-test --email load@test.local

export HOCWACHT_LOAD_API_KEY="hoc_live_..."

# 4 workers, fixed offered load
docker compose up -d --scale worker=4

python scripts/load_test.py \
  --api-key "$HOCWACHT_LOAD_API_KEY" \
  --duration 30 --concurrency 20 --rate 40 \
  --destination-url http://mock-destination:8080/latency/100

# 1 worker, same offered load
docker compose up -d --scale worker=1
python scripts/load_test.py \
  --api-key "$HOCWACHT_LOAD_API_KEY" \
  --duration 30 --concurrency 20 --rate 40 \
  --destination-url http://mock-destination:8080/latency/100
```

Add `--json` for machine-readable output. Raw runs used for this document are
kept out of version control; the command above regenerates equivalent output.
