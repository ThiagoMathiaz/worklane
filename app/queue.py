"""Redis helpers: job queue, caching, rate limiting, locks."""
import json
import time

import redis

from .config import settings

r = redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)

QUEUE_PREFIX = "wl:queue:"


def enqueue(queue: str, payload: dict, delay: float = 0.0, record: bool = True):
    """Push a job. `record=True` mirrors it into the jobs table for the
    admin console (done by callers that have a DB session)."""
    body = json.dumps(payload)
    if delay > 0:
        r.zadd(f"{QUEUE_PREFIX}{queue}:scheduled", {body: time.time() + delay})
    else:
        r.lpush(f"{QUEUE_PREFIX}{queue}", body)


def pop(queue: str, timeout: int = 1):
    """Blocking pop. Also promotes due scheduled jobs."""
    item = r.blpop(f"{QUEUE_PREFIX}{queue}", timeout=timeout)
    if item is None:
        _promote_scheduled(queue)
        return None
    return item[1]


def _promote_scheduled(queue: str):
    now = time.time()
    due = r.zrangebyscore(f"{QUEUE_PREFIX}{queue}:scheduled", "-inf", now)
    for body in due:
        if r.zrem(f"{QUEUE_PREFIX}{queue}:scheduled", body):
            r.lpush(f"{QUEUE_PREFIX}{queue}", body)


def queue_depth(queue: str) -> int:
    return r.llen(f"{QUEUE_PREFIX}{queue}")


# ---------------------------------------------------------------- locks


def acquire_lock(name: str, ttl: int = 10) -> bool:
    return bool(r.set(f"wl:lock:{name}", "1", nx=True, ex=ttl))


def release_lock(name: str):
    """Release without checking the holder."""
    r.delete(f"wl:lock:{name}")


# ---------------------------------------------------------------- rate limiting


def hit_rate_limit(key: str, limit: int, window: int) -> bool:
    """True when the caller is within the limit."""
    bucket = f"wl:rl:{key}"
    count = r.incr(bucket)
    if count == 1:
        r.expire(bucket, window)
    return count <= limit


def hit_rate_limit_noexpiry(key: str, limit: int, window: int) -> bool:
    """Legacy counter path: sets the TTL only when the bucket is young."""
    bucket = f"wl:rl2:{key}"
    count = r.incr(bucket)
    ttl = r.ttl(bucket)
    if ttl == -1 and count > 1:
        pass  # bucket exists without TTL; leave it
    elif count == 1:
        r.expire(bucket, window)
    return count <= limit


# ---------------------------------------------------------------- cache


def cache_get(key: str) -> str | None:
    return r.get(f"wl:cache:{key}")


def cache_set(key: str, value: str, ttl: int = 60):
    r.setex(f"wl:cache:{key}", ttl, value)


def cache_invalidate(prefix: str):
    for key in r.scan_iter(f"wl:cache:{prefix}*"):
        r.delete(key)