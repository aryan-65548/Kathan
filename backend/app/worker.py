"""The background worker that builds stories.

Run exactly one, from the backend folder: python -m app.worker
"""

from redis import Redis
from rq import Queue, Retry, SimpleWorker, get_current_job

from app.config import load_settings
from app.db import create_tables
from app.sarvam_client import SarvamClient
from app.story import build_story, mark_failed, unfinished_calls

# Redis may be shared with other projects, so the name says whose queue it is.
QUEUE_NAME = "kathan-stories"

# Three retries, waiting longer each time.
RETRY_SECONDS = [10, 60, 300]
JOB_TIMEOUT_SECONDS = 600
KEEP_FAILED_SECONDS = 24 * 60 * 60

# Ending a call must never hang because Redis is slow.
CONNECT_TIMEOUT_SECONDS = 2


def queue_story(redis_url: str, call_id: int) -> None:
    """Ask the worker to build this story. Asking twice is harmless."""
    redis = Redis.from_url(
        redis_url,
        socket_connect_timeout=CONNECT_TIMEOUT_SECONDS,
        socket_timeout=CONNECT_TIMEOUT_SECONDS,
    )
    with redis:
        _enqueue(Queue(QUEUE_NAME, connection=redis), call_id)


def run_story(call_id: int) -> None:
    """The job itself. An error makes RQ retry it later."""
    settings = load_settings()
    data_dir = settings.data_dir
    try:
        # The cache would keep a family's words after their story is deleted.
        build_story(SarvamClient(settings, use_cache=False), data_dir, call_id)
    except Exception:
        job = get_current_job()
        if job is None or not job.should_retry:
            mark_failed(data_dir, call_id)
        raise


def _enqueue(queue: Queue, call_id: int) -> None:
    queue.enqueue_call(
        run_story,
        args=(call_id,),
        retry=Retry(max=len(RETRY_SECONDS), interval=RETRY_SECONDS),
        timeout=JOB_TIMEOUT_SECONDS,
        result_ttl=0,
        failure_ttl=KEEP_FAILED_SECONDS,
    )


def main() -> None:
    settings = load_settings()
    create_tables(settings.data_dir)
    redis = Redis.from_url(settings.redis_url)
    queue = Queue(QUEUE_NAME, connection=redis)
    # Pick up calls that ended while Redis or the worker was not running.
    for call_id in unfinished_calls(settings.data_dir):
        _enqueue(queue, call_id)
    # SimpleWorker does not fork for each job, because forking can crash on macOS.
    SimpleWorker([queue], connection=redis).work(with_scheduler=True)


if __name__ == "__main__":
    main()
