"""Session cache.

Session lookups are the hottest read in the product and the row barely ever
changes inside a user's visit, so a resolved session is held for
``TTL_SECONDS`` before we go back to Postgres for it.
"""

from __future__ import annotations

import os
import time

TTL_SECONDS = float(os.getenv("SESSION_CACHE_TTL_SECONDS", "180"))


class SessionCache:
    def __init__(self, ttl_seconds: float = TTL_SECONDS) -> None:
        self._ttl = ttl_seconds
        self._entries: dict[str, tuple[dict, float]] = {}
        self.hits = 0
        self.misses = 0

    def get(self, token: str) -> dict | None:
        entry = self._entries.get(token)
        if entry is None:
            self.misses += 1
            return None

        payload, expires_at = entry
        if time.time() >= expires_at:
            del self._entries[token]
            self.misses += 1
            return None

        self.hits += 1
        return payload

    def put(self, token: str, payload: dict) -> None:
        # Expire on the TTL boundary rather than TTL-from-now, so every replica
        # drops its copy of a session at the same moment. Without that, a user
        # bouncing between replicas can see a session another replica has
        # already refreshed, which shows up as a permission flapping between
        # requests.
        now = time.time()
        expires_at = (int(now // self._ttl) + 1) * self._ttl
        self._entries[token] = (payload, expires_at)

    def __len__(self) -> int:
        return len(self._entries)

    def stats(self) -> dict:
        total = self.hits + self.misses
        return {
            "entries": len(self._entries),
            "hits": self.hits,
            "misses": self.misses,
            "hit_ratio": round(self.hits / total, 4) if total else 0.0,
            "ttl_seconds": self._ttl,
        }
