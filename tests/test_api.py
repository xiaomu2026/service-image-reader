import importlib
import os
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from image_read import api as api_module
from image_read.api import create_app


class FakeAnalyzer:
    def analyze(self, image_url: str, prompt: str):
        return f"raw output for {image_url} with {prompt}"


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "jobs.sqlite3"
        self.app = create_app(db_path=self.db_path, analyzer=FakeAnalyzer())
        self.client = TestClient(self.app)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_status_endpoint_returns_ok(self):
        response = self.client.get("/status")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_create_job_and_fetch_status(self):
        response = self.client.post(
            "/jobs",
            json={
                "image_url": "https://example.com/image.jpg",
                "prompt": "test prompt",
            },
        )

        self.assertEqual(response.status_code, 202)
        payload = response.json()
        self.assertIn("job_id", payload)
        self.assertEqual(payload["status"], "queued")

        status_response = self.client.get(f"/jobs/{payload['job_id']}")
        self.assertEqual(status_response.status_code, 200)
        status_payload = status_response.json()
        self.assertEqual(status_payload["job"]["status"], "queued")
        self.assertEqual(status_payload["job"]["image_url"], "https://example.com/image.jpg")
        self.assertIsNone(status_payload["job"]["result_text"])

    def test_progress_endpoint_counts_total_and_queued_jobs(self):
        self.client.post(
            "/jobs",
            json={
                "image_url": "https://example.com/image-1.jpg",
                "prompt": "prompt-1",
            },
        )
        self.client.post(
            "/jobs",
            json={
                "image_url": "https://example.com/image-2.jpg",
                "prompt": "prompt-2",
            },
        )

        response = self.client.get("/progress")

        self.assertEqual(response.status_code, 200)
        progress = response.json()["progress"]
        self.assertEqual(progress["total_jobs"], 2)
        self.assertEqual(progress["queued_jobs"], 2)
        self.assertEqual(progress["completed_jobs"], 0)

    def test_doc_endpoint_describes_core_api_contract(self):
        response = self.client.get("/doc")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["service"], "service-image-reader")
        self.assertIn("raw text", payload["behavior"]["result_contract"])
        self.assertEqual([item["path"] for item in payload["endpoints"]], ["/status", "/jobs", "/jobs/{job_id}", "/progress", "/doc"])

    def test_create_job_requires_prompt(self):
        response = self.client.post(
            "/jobs",
            json={
                "image_url": "https://example.com/image.jpg",
            },
        )

        self.assertEqual(response.status_code, 422)

    def test_default_db_path_uses_data_directory(self):
        old_image_read_db_path = os.environ.pop("IMAGE_READ_DB_PATH", None)
        old_video_read_db_path = os.environ.pop("VIDEO_READ_DB_PATH", None)
        try:
            reloaded = importlib.reload(api_module)
            self.assertEqual(
                reloaded.DEFAULT_DB_PATH,
                Path(reloaded.__file__).resolve().parent / "data" / "jobs.sqlite3",
            )
        finally:
            if old_image_read_db_path is not None:
                os.environ["IMAGE_READ_DB_PATH"] = old_image_read_db_path
            if old_video_read_db_path is not None:
                os.environ["VIDEO_READ_DB_PATH"] = old_video_read_db_path
            importlib.reload(api_module)


if __name__ == "__main__":
    unittest.main()
