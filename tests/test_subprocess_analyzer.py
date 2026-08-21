import multiprocessing
import os
import time
import unittest
from pathlib import Path

from image_read.subprocess_analyzer import SubprocessQwenImageAnalyzer


def fake_worker_target(connection, model_path: str, idle_worker_seconds: float) -> None:
    while True:
        wait_timeout = None if idle_worker_seconds <= 0 else idle_worker_seconds
        if not connection.poll(wait_timeout):
            break
        try:
            message = connection.recv()
        except EOFError:
            break

        message_type = message.get("type")
        if message_type == "shutdown":
            break
        if message_type != "analyze":
            connection.send(
                {"type": "error", "id": message.get("id"), "error": f"unsupported:{message_type}"}
            )
            continue

        prompt = str(message.get("prompt") or "")
        if prompt == "boom":
            connection.send({"type": "error", "id": message["id"], "error": "boom"})
            continue

        connection.send(
            {
                "type": "result",
                "id": message["id"],
                "result_text": (
                    f"pid={os.getpid()}|model={Path(model_path).name}|"
                    f"url={message['image_url']}|prompt={prompt}"
                ),
            }
        )

    connection.close()


class SubprocessAnalyzerTests(unittest.TestCase):
    def setUp(self):
        self.context = multiprocessing.get_context("spawn")

    def build_analyzer(self, **overrides):
        return SubprocessQwenImageAnalyzer(
            model_path=Path("/tmp/fake-model"),
            response_timeout_seconds=2,
            process_context=self.context,
            worker_target=fake_worker_target,
            **overrides,
        )

    def test_default_idle_worker_timeout_is_10_seconds(self):
        analyzer = self.build_analyzer()
        try:
            self.assertEqual(analyzer._idle_worker_seconds, 10.0)
        finally:
            analyzer.close()

    def test_analyze_runs_inside_subprocess(self):
        analyzer = self.build_analyzer(idle_worker_seconds=5)
        try:
            result = analyzer.analyze("https://example.com/image.jpg", "hello")
            state = analyzer.get_worker_state()

            self.assertIn("url=https://example.com/image.jpg", result)
            self.assertIn("prompt=hello", result)
            self.assertTrue(state["running"])
            self.assertIsInstance(state["pid"], int)
            self.assertIn(f"pid={state['pid']}", result)
        finally:
            analyzer.close()

    def test_idle_worker_exits_and_is_recreated_on_next_request(self):
        analyzer = self.build_analyzer(idle_worker_seconds=0.2)
        try:
            first_result = analyzer.analyze("https://example.com/image-1.jpg", "first")
            first_pid = analyzer.get_worker_state()["pid"]
            self.assertIn(f"pid={first_pid}", first_result)

            deadline = time.time() + 2
            while analyzer.get_worker_state()["running"] and time.time() < deadline:
                time.sleep(0.05)
                analyzer.maybe_cleanup_worker()

            self.assertFalse(analyzer.get_worker_state()["running"])

            second_result = analyzer.analyze("https://example.com/image-2.jpg", "second")
            second_pid = analyzer.get_worker_state()["pid"]
            self.assertIn(f"pid={second_pid}", second_result)
            self.assertNotEqual(first_pid, second_pid)
        finally:
            analyzer.close()

    def test_child_error_is_returned_to_parent(self):
        analyzer = self.build_analyzer(idle_worker_seconds=5)
        try:
            with self.assertRaisesRegex(RuntimeError, "boom"):
                analyzer.analyze("https://example.com/image.jpg", "boom")
        finally:
            analyzer.close()
