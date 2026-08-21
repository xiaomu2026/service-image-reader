import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote, urlparse


COMPLETED_STATUSES = ("succeeded", "failed")


def _upload_path_from_job_url(image_url: str) -> Path | None:
    if not image_url.startswith("file://"):
        return None
    return Path(unquote(urlparse(image_url).path))


class JobQueue:
    def __init__(
        self,
        db_path: Path,
        analyzer,
        now_fn: Callable[[], float] | None = None,
    ):
        self.db_path = Path(db_path)
        self.analyzer = analyzer
        self._now_fn = now_fn or time.time
        self._init_db()
        self._recover_inflight_jobs()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        return connection

    def _column_names(self, conn: sqlite3.Connection) -> set[str]:
        return {str(row["name"]) for row in conn.execute("PRAGMA table_info(jobs)")}

    def _init_db(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    image_url TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    result_text TEXT,
                    error TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            columns = self._column_names(conn)
            if "result_text" not in columns:
                conn.execute("ALTER TABLE jobs ADD COLUMN result_text TEXT")
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_jobs_status_created_at
                ON jobs (status, created_at)
                """
            )
            conn.commit()

    def _recover_inflight_jobs(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE jobs
                SET status = 'queued', updated_at = ?
                WHERE status = 'processing'
                """,
                (self._now_fn(),),
            )
            conn.commit()

    def enqueue(self, image_url: str, prompt: str) -> str:
        now = self._now_fn()
        job_id = uuid.uuid4().hex
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO jobs (id, status, image_url, prompt, result_text, error, created_at, updated_at)
                VALUES (?, 'queued', ?, ?, NULL, NULL, ?, ?)
                """,
                (job_id, image_url, prompt, now, now),
            )
            conn.commit()
        return job_id

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return self._row_to_job(row) if row else None

    def get_progress(self) -> dict[str, int]:
        counts = {
            "queued_jobs": 0,
            "processing_jobs": 0,
            "succeeded_jobs": 0,
            "failed_jobs": 0,
        }
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT status, COUNT(*) AS count
                FROM jobs
                GROUP BY status
                """
            ).fetchall()

        total_jobs = 0
        for row in rows:
            status = str(row["status"])
            count = int(row["count"])
            total_jobs += count
            key = f"{status}_jobs"
            if key in counts:
                counts[key] = count

        counts["completed_jobs"] = counts["succeeded_jobs"] + counts["failed_jobs"]
        counts["total_jobs"] = total_jobs
        return counts

    def delete_completed_jobs_older_than(self, max_age_seconds: float) -> int:
        cutoff = self._now_fn() - max_age_seconds
        with self._connect() as conn:
            upload_rows = conn.execute(
                f"""
                SELECT image_url FROM jobs
                WHERE status IN ({",".join("?" for _ in COMPLETED_STATUSES)})
                  AND created_at < ?
                  AND image_url LIKE 'file://%'
                """,
                (*COMPLETED_STATUSES, cutoff),
            ).fetchall()
            cursor = conn.execute(
                f"""
                DELETE FROM jobs
                WHERE status IN ({",".join("?" for _ in COMPLETED_STATUSES)})
                  AND created_at < ?
                """,
                (*COMPLETED_STATUSES, cutoff),
            )
            conn.commit()

        for row in upload_rows:
            upload_path = _upload_path_from_job_url(str(row["image_url"]))
            if upload_path is None:
                continue
            try:
                upload_path.unlink(missing_ok=True)
            except OSError:
                pass
        return int(cursor.rowcount or 0)

    def process_next_job(self) -> str | None:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                """
                SELECT * FROM jobs
                WHERE status = 'queued'
                ORDER BY created_at ASC
                LIMIT 1
                """
            ).fetchone()
            if row is None:
                conn.commit()
                return None

            job_id = row["id"]
            conn.execute(
                "UPDATE jobs SET status = 'processing', updated_at = ? WHERE id = ?",
                (self._now_fn(), job_id),
            )
            conn.commit()

        try:
            result = self.analyzer.analyze(row["image_url"], row["prompt"])
        except Exception as exc:
            with self._connect() as conn:
                conn.execute(
                    "UPDATE jobs SET status = 'failed', error = ?, updated_at = ? WHERE id = ?",
                    (str(exc), self._now_fn(), job_id),
                )
                conn.commit()
            self._delete_upload_file(str(row["image_url"]))
            return job_id

        with self._connect() as conn:
            conn.execute(
                "UPDATE jobs SET status = 'succeeded', result_text = ?, updated_at = ? WHERE id = ?",
                (str(result), self._now_fn(), job_id),
            )
            conn.commit()
        self._delete_upload_file(str(row["image_url"]))
        return job_id

    def _delete_upload_file(self, image_url: str) -> None:
        upload_path = _upload_path_from_job_url(image_url)
        if upload_path is None:
            return
        try:
            upload_path.unlink(missing_ok=True)
        except OSError:
            pass

    def _row_to_job(self, row: sqlite3.Row) -> dict[str, Any]:
        row_keys = set(row.keys())
        result_text = row["result_text"] if "result_text" in row_keys else None
        if result_text is None and "result_json" in row_keys:
            result_text = row["result_json"]
        return {
            "id": row["id"],
            "status": row["status"],
            "image_url": row["image_url"],
            "prompt": row["prompt"],
            "result_text": result_text,
            "error": row["error"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }


class JobWorker:
    def __init__(
        self,
        queue: JobQueue,
        poll_interval: float = 1.0,
        cleanup_interval_seconds: float = 3 * 60 * 60,
        completed_job_ttl_seconds: float = 24 * 60 * 60,
        time_fn: Callable[[], float] | None = None,
    ):
        self.queue = queue
        self.poll_interval = poll_interval
        self.cleanup_interval_seconds = cleanup_interval_seconds
        self.completed_job_ttl_seconds = completed_job_ttl_seconds
        self._time_fn = time_fn or time.monotonic
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="image-read-worker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        next_cleanup_at = self._time_fn()
        while not self._stop_event.is_set():
            now = self._time_fn()
            if now >= next_cleanup_at:
                delete_completed_jobs_older_than = getattr(self.queue, "delete_completed_jobs_older_than", None)
                if callable(delete_completed_jobs_older_than):
                    delete_completed_jobs_older_than(self.completed_job_ttl_seconds)
                next_cleanup_at = now + self.cleanup_interval_seconds
            processed = self.queue.process_next_job()
            if processed is None:
                maybe_cleanup_worker = getattr(self.queue.analyzer, "maybe_cleanup_worker", None)
                if callable(maybe_cleanup_worker):
                    maybe_cleanup_worker()
                maybe_unload_idle_model = getattr(self.queue.analyzer, "maybe_unload_idle_model", None)
                if callable(maybe_unload_idle_model):
                    maybe_unload_idle_model()
                self._stop_event.wait(self.poll_interval)
