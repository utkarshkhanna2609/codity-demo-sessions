# sessions

Session resolution for the product. `session-api` turns a session token into
the account behind it and is called on effectively every authenticated
request, so resolved sessions are cached and Postgres only sees the misses.

```
product ──▶ session-api ──▶ Postgres
              :8097           :5443
                 │
                 ▼
            Prometheus ──▶ Grafana (alerting)
              :9093          :3003
```

## Running locally

```bash
docker compose up -d --build
curl -s localhost:8097/v1/sessions/sess-000123 | jq
curl -s localhost:8097/status | jq
```

The first boot seeds 2,000 users, one live session each, and 6M activity rows —
allow it a couple of minutes before `session-api` comes up healthy. If the API
exits once while Postgres is still initialising, `docker compose up -d` again.

Grafana is on <http://localhost:3003> (`admin` / `admin`) with Prometheus
provisioned and two alert rules under **Alerts → session-api**.

## Data model

| Table | Rows | Notes |
|---|---|---|
| `users` | 2,000 | account and plan |
| `sessions` | 2,000 | one live session per user, `token` is the primary key |
| `activity` | 6,000,000 | append-only feed; a session lookup returns the user's count |

## Caching

A resolved session is held for `SESSION_CACHE_TTL_SECONDS` (default 180).
Entries expire on the TTL boundary rather than TTL-from-insert so that every
replica drops its copy of a session at the same moment — otherwise a user
bouncing between replicas can see a session one replica has already refreshed.

`GET /status` reports the live cache and pool:

```bash
curl -s localhost:8097/status | jq '{cache, pool}'
```

## Connection pool

`POOL_MAX_SIZE` (default 10) connections, and a request waits
`POOL_ACQUIRE_TIMEOUT` (default 2s) for a free one before returning 503. The
timeout is deliberate: queueing forever behind a busy pool turns a slow
database into an unbounded latency tail.

## Metrics and alerts

| Metric | Meaning |
|---|---|
| `session_lookup_duration_seconds` | Histogram by outcome: `hit`, `fill`, `miss`, `error` |
| `session_lookup_errors_total` | Failed lookups by reason (`pool_timeout`, …) |
| `session_cache_entries` | Sessions currently cached |
| `session_pool_connections_in_use` | Pool connections checked out |

Provisioned alert rules:

- **session-api cannot get a database connection** — any `session_lookup_errors_total` rate, critical
- **session-api lookup latency is elevated** — p95 above 250ms for 2m, warning
