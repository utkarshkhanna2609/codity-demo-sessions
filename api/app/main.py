"""session-api — resolves a session token to the account behind it.

Called on effectively every authenticated request in the product, so the
resolved session is cached and Postgres only sees the misses.
"""

from __future__ import annotations

import logging
import os
import time

import asyncpg
from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

from .cache import SessionCache
from .logging_setup import configure_logging

configure_logging()
logger = logging.getLogger("session-api")

DSN = os.getenv("DATABASE_URL", "postgresql://sessions:sessions@postgres:5432/sessions")
POOL_MAX_SIZE = int(os.getenv("POOL_MAX_SIZE", "10"))
POOL_MIN_SIZE = int(os.getenv("POOL_MIN_SIZE", "2"))
# How long a request will wait for a free connection before giving up.
POOL_ACQUIRE_TIMEOUT = float(os.getenv("POOL_ACQUIRE_TIMEOUT", "2.0"))

LOOKUP_LATENCY = Histogram(
    "session_lookup_duration_seconds",
    "Wall time to resolve a session token",
    ["outcome"],
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0),
)
LOOKUP_ERRORS = Counter(
    "session_lookup_errors_total",
    "Session lookups that failed",
    ["reason"],
)
CACHE_ENTRIES = Gauge("session_cache_entries", "Sessions currently cached")
POOL_IN_USE = Gauge("session_pool_connections_in_use", "Pool connections checked out")

QUERY = """
SELECT s.token,
       s.user_id,
       u.email,
       u.plan,
       (SELECT count(*) FROM activity a WHERE a.user_id = s.user_id) AS activity_count
FROM sessions s
JOIN users u ON u.id = s.user_id
WHERE s.token = $1
"""

app = FastAPI(title="session-api")
cache = SessionCache()
pool: asyncpg.Pool | None = None


@app.on_event("startup")
async def _startup() -> None:
    global pool
    pool = await asyncpg.create_pool(
        DSN, min_size=POOL_MIN_SIZE, max_size=POOL_MAX_SIZE, command_timeout=10
    )
    logger.info(
        "session-api ready",
        extra={"event": "startup", "pool_max_size": POOL_MAX_SIZE, "cache_ttl": cache.stats()["ttl_seconds"]},
    )


@app.on_event("shutdown")
async def _shutdown() -> None:
    if pool is not None:
        await pool.close()


@app.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok", "service": "session-api"}


@app.get("/status")
async def status() -> dict:
    return {
        "service": "session-api",
        "cache": cache.stats(),
        "pool": {
            "size": pool.get_size() if pool else 0,
            "idle": pool.get_idle_size() if pool else 0,
            "max_size": POOL_MAX_SIZE,
        },
    }


@app.get("/metrics")
async def metrics() -> Response:
    CACHE_ENTRIES.set(len(cache))
    if pool is not None:
        POOL_IN_USE.set(pool.get_size() - pool.get_idle_size())
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/v1/sessions/{token}")
async def resolve_session(token: str) -> JSONResponse:
    started = time.perf_counter()

    cached = cache.get(token)
    if cached is not None:
        LOOKUP_LATENCY.labels(outcome="hit").observe(time.perf_counter() - started)
        return JSONResponse(cached)

    assert pool is not None
    try:
        async with pool.acquire(timeout=POOL_ACQUIRE_TIMEOUT) as connection:
            row = await connection.fetchrow(QUERY, token)
    except TimeoutError:
        LOOKUP_ERRORS.labels(reason="pool_timeout").inc()
        LOOKUP_LATENCY.labels(outcome="error").observe(time.perf_counter() - started)
        logger.error(
            "timed out waiting for a database connection",
            extra={
                "event": "pool_timeout",
                "token": token[:12],
                "pool_size": pool.get_size(),
                "pool_idle": pool.get_idle_size(),
            },
        )
        return JSONResponse({"error": "session store unavailable"}, status_code=503)
    except Exception as exc:
        LOOKUP_ERRORS.labels(reason=type(exc).__name__).inc()
        LOOKUP_LATENCY.labels(outcome="error").observe(time.perf_counter() - started)
        logger.error(
            "session lookup failed",
            extra={"event": "lookup_failed", "token": token[:12], "reason": type(exc).__name__},
        )
        return JSONResponse({"error": "session store unavailable"}, status_code=503)

    if row is None:
        LOOKUP_LATENCY.labels(outcome="miss").observe(time.perf_counter() - started)
        return JSONResponse({"error": "unknown session"}, status_code=404)

    payload = {
        "token": row["token"],
        "user_id": row["user_id"],
        "email": row["email"],
        "plan": row["plan"],
        "activity_count": row["activity_count"],
    }
    cache.put(token, payload)
    LOOKUP_LATENCY.labels(outcome="fill").observe(time.perf_counter() - started)
    return JSONResponse(payload)
