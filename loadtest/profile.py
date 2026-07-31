"""Replays session-resolution traffic.

Authenticated traffic concentrates on whoever is currently online, so the
profile works a hot set of tokens rather than spreading over the whole table.

    TARGET_URL          session-api base URL
    REQUESTS_PER_SECOND steady offered rate (default 60)
    HOT_SESSIONS        size of the online set (default 200)
"""

from __future__ import annotations

import asyncio
import os
import random

import httpx

TARGET = os.getenv("TARGET_URL", "http://session-api:8097")
RPS = float(os.getenv("REQUESTS_PER_SECOND", "150"))
HOT_SESSIONS = int(os.getenv("HOT_SESSIONS", "2000"))

TOKENS = [f"sess-{i:06d}" for i in range(1, HOT_SESSIONS + 1)]


async def _fire(client: httpx.AsyncClient) -> None:
    try:
        await client.get(f"/v1/sessions/{random.choice(TOKENS)}")
    except Exception:
        pass


async def main() -> None:
    async with httpx.AsyncClient(base_url=TARGET, timeout=30.0) as client:
        for _ in range(90):
            try:
                if (await client.get("/healthz")).status_code == 200:
                    break
            except Exception:
                pass
            await asyncio.sleep(1)

        print(f"traffic: {HOT_SESSIONS} online sessions against {TARGET} at {RPS}/s", flush=True)
        loop = asyncio.get_running_loop()
        tasks: set[asyncio.Task] = set()
        next_at = loop.time()
        while True:
            now = loop.time()
            next_at += 1.0 / RPS
            delay = next_at - now
            if delay > 0:
                await asyncio.sleep(delay)
            else:
                next_at = now

            task = asyncio.create_task(_fire(client))
            tasks.add(task)
            task.add_done_callback(tasks.discard)


if __name__ == "__main__":
    asyncio.run(main())
