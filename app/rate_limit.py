from __future__ import annotations

import time
from collections import defaultdict
from threading import Lock

from fastapi import HTTPException, Request

from app.config import get_settings

settings = get_settings()
_memory: dict[str, list[float]] = defaultdict(list)
_lock = Lock()

try:
    import redis

    _redis = redis.Redis.from_url(settings.redis_url, decode_responses=True) if settings.redis_url else None
except Exception:  # pragma: no cover - local fallback
    _redis = None


class RateLimit:
    """Redis-backed fixed-window limiter with a process-local fallback for development."""

    def __init__(self, limit: int = 20, window_seconds: int = 60, namespace: str = "api") -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self.namespace = namespace

    def __call__(self, request: Request) -> None:
        client = request.client.host if request.client else "unknown"
        window = int(time.time() // self.window_seconds)
        key = f"rate:{self.namespace}:{client}:{window}"
        if _redis is not None:
            try:
                count = _redis.incr(key)
                if count == 1:
                    _redis.expire(key, self.window_seconds + 1)
                if count > self.limit:
                    raise HTTPException(status_code=429, detail="Too many requests; retry later")
                return
            except HTTPException:
                raise
            except Exception:
                pass

        now = time.time()
        cutoff = now - self.window_seconds
        with _lock:
            values = [ts for ts in _memory[key] if ts >= cutoff]
            if len(values) >= self.limit:
                raise HTTPException(status_code=429, detail="Too many requests; retry later")
            values.append(now)
            _memory[key] = values
