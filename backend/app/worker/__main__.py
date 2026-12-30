"""The worker: `uv run python -m app.worker` (from backend/, with Postgres and Redis running).

At start-up it starts its inference process and loads the real 2D models once (D152). That takes
20 seconds or more; if the models cannot be loaded, the log says why and 2D scans fail with
"model not available". The real 3D models (D178) have their own process. It starts here too when
there is memory for it beside the report model (D241), otherwise with the first 3D study; if they
cannot be loaded, 3D studies fail the same way. There is no fallback to the mock. With the
local-model report writer it also asks Ollama, in the background, to load the report model and
keep it loaded (D168).

Takes one job at a time from the Redis queues: scans to analyse (app/worker/process.py), then
reports to write (app/worker/report_job.py). Sweeps at
start-up and every minute (app/worker/sweep.py), and then signs the newest audit entry
(app/services/audit_head.py). Several workers may run at once: a scan is
claimed in the database, so it is never processed twice. Stop with Ctrl+C. Logs name scans by id
only, never by anything from the file.
"""

import logging
import threading
import time
from collections.abc import Callable

from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.memory import FreeMemory, free_memory
from app.core.rate_limit import RedisContext
from app.db.session import get_sessionmaker
from app.inference.registry import ANALYZER_FOR, DEFAULT_ANALYZER
from app.models import InputType
from app.reports.interfaces import ReportWriter
from app.reports.llm_writer import LlmReportWriter
from app.reports.registry import make_writer
from app.services import job_queue
from app.services.audit_head import AuditHead
from app.services.storage import FileStore
from app.worker.inference_client import (
    STUDY_NEEDS_MB,
    InferenceService,
    Study3dService,
    ThreeDAnalysis,
    TwoDAnalysis,
)
from app.worker.process import process_scan
from app.worker.report_job import process_report
from app.worker.sweep import sweep

logger = logging.getLogger("app.worker")

WAIT_SECONDS = 5  # how long one queue read blocks
SWEEP_EVERY_SECONDS = 60
REDIS_RETRY_SECONDS = 5


# The report model with its context, in memory (5.4 GB on disk, about 6 GB loaded).
REPORT_NEEDS_MB = 6500


def run_job(
    db: Session,
    store: FileStore,
    redis: RedisContext,
    settings: Settings,
    *,
    queue: str,
    raw: str,
    writer: ReportWriter,
    two_d: TwoDAnalysis | None = None,
    three_d: ThreeDAnalysis | None = None,
    analyzer: str = DEFAULT_ANALYZER,
) -> None:
    """One job from one of the two queues. Never raises: one bad job must not stop the worker, and
    the sweep marks what it left behind as interrupted."""
    is_report = queue == job_queue.report_queue_key(redis)
    job_id = job_queue.decode_report_job(raw) if is_report else job_queue.decode_job(raw)
    if job_id is None:
        logger.warning("dropped a malformed job")
        return
    try:
        if is_report:
            if isinstance(three_d, Study3dService):
                three_d.close_if_short(REPORT_NEEDS_MB)  # D238
            process_report(db, store, job_id, writer=writer)
        else:
            process_scan(
                db,
                store,
                job_id,
                uncertain_threshold=settings.uncertain_threshold,
                analyzer=analyzer,
                two_d=two_d,
                three_d=three_d,
                make_room=three_d.make_room_to_read
                if isinstance(three_d, Study3dService)
                else None,
            )
    except Exception:
        logger.exception("%s %s: unexpected error", "report" if is_report else "scan", job_id)


def room_to_preload(writer: ReportWriter, memory: FreeMemory | None = None) -> bool:
    """Only when the 3D models and the report model fit in memory together (D241)."""
    needed = STUDY_NEEDS_MB + (REPORT_NEEDS_MB if isinstance(writer, LlmReportWriter) else 0)
    return (memory or free_memory()).holds(needed)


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
    # In this order: a waiting scan goes before a waiting report.
    queues = [job_queue.queue_key(redis), job_queue.report_queue_key(redis)]
    logger.info("worker started; storage %s", settings.storage_dir)
    two_d = InferenceService(
        settings.gate2_model_dir,
        settings.cls4_model_dir,
        settings.seg2d_model_path,
        settings.cls2d_crop_model_dir,
        robust=settings.robust_2d_preprocess == "on",
    )
    logger.info("2D images brought into the training form first: %s", settings.robust_2d_preprocess)
    two_d.start()  # logs whether the 2D models are ready; a failure is retried by later scans
    # One writer for every report; the library opens with the first report (reports/registry.py).
    writer = make_writer(settings)
    logger.info("report writer: %s", writer.name)
    three_d = Study3dService(
        settings.seg3d_model_dir,
        settings.cls3d_model_dir,
        settings.hdbet_model_dir,
        settings.gate2_model_dir,
        device=settings.inference_device,
        mirroring=settings.inference_mirroring,
        before_study=writer.release if isinstance(writer, LlmReportWriter) else None,
    )
    if isinstance(writer, LlmReportWriter):
        writer.make_room = three_d.close
    if room_to_preload(writer):
        three_d.start()  # logs whether they are ready; a failure is retried by the first study
    else:
        logger.info(
            "3D models: too little free memory now; loaded with the first 3D study (%s)",
            ANALYZER_FOR[InputType.VOLUME_3D],
        )
    if isinstance(writer, LlmReportWriter):
        # Load the local model once, in the background, so scans are not held up (D168).
        threading.Thread(target=writer.warm, name="warm-report-model", daemon=True).start()
    try:
        _loop(sessions, store, redis, settings, queues, two_d, three_d, writer)
    finally:
        two_d.close()
        three_d.close()


def _loop(
    sessions: Callable[[], Session],
    store: FileStore,
    redis: RedisContext,
    settings: Settings,
    queues: list[str],
    two_d: TwoDAnalysis,
    three_d: ThreeDAnalysis,
    writer: ReportWriter,
) -> None:
    last_sweep = 0.0
    audit_head = AuditHead(settings.storage_dir, settings.audit_head_key.get_secret_value())
    if not audit_head.enabled:
        logger.warning("AUDIT_HEAD_KEY is not set: the newest audit entry is not signed")
    while True:
        try:
            if time.monotonic() - last_sweep >= SWEEP_EVERY_SECONDS:
                with sessions() as db:
                    sweep(db, store, redis)
                audit_head.keep_signed(sessions)  # D253
                last_sweep = time.monotonic()
            item = redis.client.brpop(queues, timeout=WAIT_SECONDS)
        except RedisError:
            logger.warning("Redis unreachable; retrying in %s s", REDIS_RETRY_SECONDS)
            time.sleep(REDIS_RETRY_SECONDS)
            continue
        if item is None:
            continue
        with sessions() as db:
            run_job(
                db,
                store,
                redis,
                settings,
                queue=str(item[0]),
                raw=str(item[1]),
                writer=writer,
                two_d=two_d,
                three_d=three_d,
                analyzer=ANALYZER_FOR[InputType.VOLUME_3D],
            )


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        logger.info("worker stopped")
