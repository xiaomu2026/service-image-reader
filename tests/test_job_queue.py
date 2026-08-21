import tempfile
import time
import unittest
from pathlib import Path

from image_read.job_queue import JobQueue, JobWorker


class FakeAnalyzer:
    def __init__(self, result_text: str = "raw model output"):
        self.calls = []
        self.idle_unload_checks = 0
        self.result_text = result_text

    def analyze(self, image_url: str, prompt: str):
        self.calls.append((image_url, prompt))
        return self.result_text

    def maybe_unload_idle_model(self):
        self.idle_unload_checks += 1
        return False


class FailingAnalyzer(FakeAnalyzer):
    def analyze(self, image_url: str, prompt: str):
        self.calls.append((image_url, prompt))
        raise RuntimeError("inference failed")


class FakeWorkerQueue:
    def __init__(self):
        self.analyzer = FakeAnalyzer()
        self.cleanup_calls = []
        self.process_calls = 0

    def process_next_job(self):
        self.process_calls += 1
        return None

    def delete_completed_jobs_older_than(self, max_age_seconds: float):
        self.cleanup_calls.append(max_age_seconds)
        return 0


class FakeClock:
    def __init__(self, now: float = 1000.0):
        self._now = now

    def time(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += seconds


class JobQueueTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "jobs.sqlite3"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_enqueue_and_process_single_job(self):
        analyzer = FakeAnalyzer()
        queue = JobQueue(self.db_path, analyzer=analyzer)

        job_id = queue.enqueue("https://example.com/1.jpg", "prompt-1")
        queued = queue.get_job(job_id)

        self.assertEqual(queued["status"], "queued")
        self.assertIsNone(queued["result_text"])

        processed = queue.process_next_job()

        self.assertEqual(processed, job_id)
        done = queue.get_job(job_id)
        self.assertEqual(done["status"], "succeeded")
        self.assertEqual(done["result_text"], "raw model output")
        self.assertEqual(analyzer.calls, [("https://example.com/1.jpg", "prompt-1")])

    def test_process_next_job_deletes_upload_file_after_success(self):
        analyzer = FakeAnalyzer()
        queue = JobQueue(self.db_path, analyzer=analyzer)
        uploads_dir = self.db_path.parent / "uploads"
        uploads_dir.mkdir(parents=True)
        upload = uploads_dir / "upload.jpg"
        upload.write_bytes(b"image-bytes")

        job_id = queue.enqueue(upload.resolve().as_uri(), "prompt")
        processed = queue.process_next_job()

        self.assertEqual(processed, job_id)
        self.assertEqual(queue.get_job(job_id)["status"], "succeeded")
        self.assertFalse(upload.exists())

    def test_process_next_job_deletes_upload_file_after_failure(self):
        analyzer = FailingAnalyzer()
        queue = JobQueue(self.db_path, analyzer=analyzer)
        uploads_dir = self.db_path.parent / "uploads"
        uploads_dir.mkdir(parents=True)
        upload = uploads_dir / "upload.jpg"
        upload.write_bytes(b"image-bytes")

        job_id = queue.enqueue(upload.resolve().as_uri(), "prompt")
        processed = queue.process_next_job()

        self.assertEqual(processed, job_id)
        job = queue.get_job(job_id)
        self.assertEqual(job["status"], "failed")
        self.assertIn("inference failed", job["error"])
        self.assertFalse(upload.exists())

    def test_process_next_job_keeps_fifo_order(self):
        analyzer = FakeAnalyzer()
        queue = JobQueue(self.db_path, analyzer=analyzer)

        first = queue.enqueue("https://example.com/1.jpg", "prompt-1")
        second = queue.enqueue("https://example.com/2.jpg", "prompt-2")

        processed_first = queue.process_next_job()
        processed_second = queue.process_next_job()

        self.assertEqual(processed_first, first)
        self.assertEqual(processed_second, second)
        self.assertEqual(
            analyzer.calls,
            [
                ("https://example.com/1.jpg", "prompt-1"),
                ("https://example.com/2.jpg", "prompt-2"),
            ],
        )

    def test_requeues_processing_jobs_on_startup(self):
        analyzer = FakeAnalyzer()
        queue = JobQueue(self.db_path, analyzer=analyzer)

        job_id = queue.enqueue("https://example.com/1.jpg", "prompt-1")
        now = time.time()
        with queue._connect() as conn:
            conn.execute(
                "UPDATE jobs SET status = 'processing', updated_at = ? WHERE id = ?",
                (now, job_id),
            )
            conn.commit()

        restarted_queue = JobQueue(self.db_path, analyzer=analyzer)
        recovered = restarted_queue.get_job(job_id)

        self.assertEqual(recovered["status"], "queued")

    def test_get_progress_counts_total_and_queued_jobs(self):
        analyzer = FakeAnalyzer()
        queue = JobQueue(self.db_path, analyzer=analyzer)

        first = queue.enqueue("https://example.com/1.jpg", "prompt-1")
        second = queue.enqueue("https://example.com/2.jpg", "prompt-2")
        queue.process_next_job()

        progress = queue.get_progress()

        self.assertEqual(progress["total_jobs"], 2)
        self.assertEqual(progress["queued_jobs"], 1)
        self.assertEqual(progress["succeeded_jobs"], 1)
        self.assertEqual(progress["failed_jobs"], 0)
        self.assertEqual(progress["completed_jobs"], 1)
        self.assertEqual(queue.get_job(first)["status"], "succeeded")
        self.assertEqual(queue.get_job(second)["status"], "queued")

    def test_delete_completed_jobs_older_than_removes_only_old_terminal_jobs(self):
        clock = FakeClock(now=1_000_000.0)
        analyzer = FakeAnalyzer()
        queue = JobQueue(self.db_path, analyzer=analyzer, now_fn=clock.time)

        old_success = queue.enqueue("https://example.com/success.jpg", "prompt")
        old_failed = queue.enqueue("https://example.com/failed.jpg", "prompt")
        old_queued = queue.enqueue("https://example.com/queued.jpg", "prompt")
        fresh_success = queue.enqueue("https://example.com/fresh.jpg", "prompt")

        with queue._connect() as conn:
            conn.execute(
                "UPDATE jobs SET status = 'succeeded', result_text = 'ok', created_at = ?, updated_at = ? WHERE id = ?",
                (clock.time() - 90_000, clock.time() - 90_000, old_success),
            )
            conn.execute(
                "UPDATE jobs SET status = 'failed', error = 'boom', created_at = ?, updated_at = ? WHERE id = ?",
                (clock.time() - 90_000, clock.time() - 90_000, old_failed),
            )
            conn.execute(
                "UPDATE jobs SET status = 'queued', created_at = ?, updated_at = ? WHERE id = ?",
                (clock.time() - 90_000, clock.time() - 90_000, old_queued),
            )
            conn.execute(
                "UPDATE jobs SET status = 'succeeded', result_text = 'fresh', created_at = ?, updated_at = ? WHERE id = ?",
                (clock.time() - 60, clock.time() - 60, fresh_success),
            )
            conn.commit()

        deleted = queue.delete_completed_jobs_older_than(24 * 60 * 60)

        self.assertEqual(deleted, 2)
        self.assertIsNone(queue.get_job(old_success))
        self.assertIsNone(queue.get_job(old_failed))
        self.assertIsNotNone(queue.get_job(old_queued))
        self.assertIsNotNone(queue.get_job(fresh_success))

    def test_delete_completed_jobs_older_than_removes_uploaded_files(self):
        clock = FakeClock(now=1_000_000.0)
        analyzer = FakeAnalyzer()
        queue = JobQueue(self.db_path, analyzer=analyzer, now_fn=clock.time)

        uploads_dir = self.db_path.parent / "uploads"
        uploads_dir.mkdir(parents=True)
        old_upload = uploads_dir / "old.jpg"
        old_upload.write_bytes(b"old-image-bytes")
        fresh_upload = uploads_dir / "fresh.jpg"
        fresh_upload.write_bytes(b"fresh-image-bytes")

        old_success = queue.enqueue(old_upload.resolve().as_uri(), "prompt")
        fresh_success = queue.enqueue(fresh_upload.resolve().as_uri(), "prompt")

        with queue._connect() as conn:
            conn.execute(
                "UPDATE jobs SET status = 'succeeded', result_text = 'ok', created_at = ?, updated_at = ? WHERE id = ?",
                (clock.time() - 90_000, clock.time() - 90_000, old_success),
            )
            conn.execute(
                "UPDATE jobs SET status = 'succeeded', result_text = 'ok', created_at = ?, updated_at = ? WHERE id = ?",
                (clock.time() - 60, clock.time() - 60, fresh_success),
            )
            conn.commit()

        deleted = queue.delete_completed_jobs_older_than(24 * 60 * 60)

        self.assertEqual(deleted, 1)
        self.assertFalse(old_upload.exists())
        self.assertTrue(fresh_upload.exists())

    def test_worker_checks_idle_unload_while_queue_is_empty(self):
        analyzer = FakeAnalyzer()
        queue = JobQueue(self.db_path, analyzer=analyzer)
        worker = JobWorker(queue=queue, poll_interval=0.01)

        worker.start()
        try:
            deadline = time.time() + 0.2
            while analyzer.idle_unload_checks == 0 and time.time() < deadline:
                time.sleep(0.01)
        finally:
            worker.stop()

        self.assertGreater(analyzer.idle_unload_checks, 0)

    def test_worker_runs_periodic_completed_job_cleanup(self):
        queue = FakeWorkerQueue()
        worker = JobWorker(
            queue=queue,
            poll_interval=0.01,
            cleanup_interval_seconds=0.01,
            completed_job_ttl_seconds=24 * 60 * 60,
        )

        worker.start()
        try:
            deadline = time.time() + 0.2
            while not queue.cleanup_calls and time.time() < deadline:
                time.sleep(0.01)
        finally:
            worker.stop()

        self.assertTrue(queue.cleanup_calls)
        self.assertEqual(queue.cleanup_calls[0], 24 * 60 * 60)


if __name__ == "__main__":
    unittest.main()
