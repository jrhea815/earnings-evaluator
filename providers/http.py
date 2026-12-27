"""Throttling, retry with backoff and a small in-memory TTL cache shared by every provider."""
from __future__ import annotations

import functools
import random
import threading
import time

_locks: dict[str, threading.Lock] = {}
_last: dict[str, float] = {}


def throttle(key: str, min_interval: float) -> None:
    """Wait so calls sharing `key` are at least `min_interval` seconds apart."""
    lock = _locks.setdefault(key, threading.Lock())
    with lock:
        wait = _last.get(key, 0) + min_interval - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last[key] = time.monotonic()


def retry(fn, attempts: int = 3, base_delay: float = 1.5, retry_on=(Exception,), give_up_on=()):
    """Call fn(); on failure wait base_delay * 2^i (+ jitter) and try again."""
    for i in range(attempts):
        try:
            return fn()
        except give_up_on:
            raise
        except retry_on:
            if i == attempts - 1:
                raise
            time.sleep(base_delay * (2 ** i) + random.uniform(0, 0.5))


def ttl_cache(seconds: float):
    """Memoize by arguments for `seconds`. Exceptions are not cached."""
    def deco(fn):
        store: dict = {}

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            key = (args, tuple(sorted(kwargs.items())))
            hit = store.get(key)
            if hit and time.monotonic() - hit[0] < seconds:
                return hit[1]
            val = fn(*args, **kwargs)
            store[key] = (time.monotonic(), val)
            return val
        wrapper.cache_clear = store.clear
        return wrapper
    return deco
