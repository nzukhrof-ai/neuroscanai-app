"""The worker: `uv run python -m app.worker` (from backend/, with Postgres and Redis running).

Takes one job at a time from the Redis queue and processes it (app/worker/process.py); sweeps at
start-up and every minute (app/worker/sweep.py). Several workers may run at once: a scan is
claimed in the database, so it is never processed twice. Stop with Ctrl+C. Logs name scans by id
only, never by anything from the file.
"""

import logging
import time

from redis import Redis
from redis.exceptions import RedisError

from app.core.config import get_settings
from app.core.rate_limit import RedisContext
from app.db.session import get_sessionmaker
from app.services import job_queue
from app.services.storage import FileStore
from app.worker.process import process_scan
from app.worker.sweep import sweep

logger = logging.getLogger("app.worker")

WAIT_SECONDS = 5  # how long one queue read blocks
SWEEP_EVERY_SECONDS = 60
REDIS_RETRY_SECONDS = 5


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = get_settings()
    store = FileStore(settings.storage_dir, settings.master_key_bytes)
    redis = RedisContext(
        Redis.from_url(
            str(settings.redis_url),
            decode_responses=True,
            socket_timeout=WAIT_SECONDS + 5,  # longer than the blocking read
            socket_connect_timeout=5,
        )
    )
    sessions = get_sessionmaker()
    queue = job_queue.queue_key(redis)
    logger.info("worker started; storage %s", settings.storage_dir)

    last_sweep = 0.0
    while True:
        try:
            if time.monotonic() - last_sweep >= SWEEP_EVERY_SECONDS:
                with sessions() as db:
                    sweep(db, store, redis)
                last_sweep = time.monotonic()
            item = redis.client.brpop([queue], timeout=WAIT_SECONDS)
        except RedisError:
            logger.warning("Redis unreachable; retrying in %s s", REDIS_RETRY_SECONDS)
            time.sleep(REDIS_RETRY_SECONDS)
            continue
        if item is None:
            continue
        scan_id = job_queue.decode_job(str(item[1]))
        if scan_id is None:
            logger.warning("dropped a malformed job")
            continue
        with sessions() as db:
            try:
                process_scan(db, store, scan_id, uncertain_threshold=settings.uncertain_threshold)
            except Exception:
                # Never crash the loop on one scan; the sweep marks it interrupted later.
                logger.exception("scan %s: unexpected error", scan_id)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        logger.info("worker stopped")
