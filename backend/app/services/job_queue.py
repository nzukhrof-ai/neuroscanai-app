"""The analysis job queue in Redis.

A job is only the scan id, as JSON: no file data, no names, nothing that could be unsafe to load.
The database (`scans.status`) is the source of truth; Redis only says "look at this scan". If a job
is lost (Redis restarted, worker crashed), the worker finds the scan still queued in the database
and queues it again on start-up (M3 commit 3).
"""

import json
import uuid

from redis.exceptions import RedisError

from app.core.rate_limit import RedisContext, RedisUnavailableError

QUEUE = "queue:scans"  # waiting jobs; the API pushes on the left, the worker takes from the right


def queue_key(redis: RedisContext) -> str:
    return redis.key(QUEUE)


def encode_job(scan_id: uuid.UUID) -> str:
    return json.dumps({"scan_id": str(scan_id)}, separators=(",", ":"))


def decode_job(raw: str) -> uuid.UUID | None:
    """The scan id from a job, or None if the job is malformed (it is then dropped)."""
    try:
        data = json.loads(raw)
        return uuid.UUID(data["scan_id"]) if isinstance(data, dict) else None
    except (ValueError, KeyError, TypeError):
        return None


def enqueue_scan(redis: RedisContext, scan_id: uuid.UUID) -> None:
    try:
        redis.client.lpush(queue_key(redis), encode_job(scan_id))
    except RedisError as exc:
        raise RedisUnavailableError from exc
