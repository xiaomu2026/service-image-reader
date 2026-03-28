import time
import unittest
import weakref
from pathlib import Path
from unittest.mock import patch

from image_read.model_service import QwenImageAnalyzer


RAW_RESPONSE = "模型原始输出"


class FakeClock:
    def __init__(self, now: float = 1000.0):
        self._now = now

    def time(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += seconds


class RefableArtifact:
    pass


class ModelServiceTests(unittest.TestCase):
    def test_default_idle_unload_timeout_is_30_seconds(self):
        analyzer = QwenImageAnalyzer(start_idle_monitor=False)
        try:
            self.assertEqual(analyzer._idle_unload_seconds, 30.0)
        finally:
            analyzer.close()

    def test_analyze_returns_raw_model_text(self):
        with (
            patch("image_read.model_service.load_model", return_value=("model-1", "processor-1")),
            patch("image_read.model_service.download_image", return_value=object()),
            patch("image_read.model_service.run_inference", return_value=RAW_RESPONSE) as run_inference_mock,
        ):
            analyzer = QwenImageAnalyzer(
                model_path=Path("/tmp/fake-model"),
                start_idle_monitor=False,
            )
            try:
                result = analyzer.analyze("https://example.com/image.jpg", "prompt")

                self.assertEqual(result, RAW_RESPONSE)
                self.assertEqual(run_inference_mock.call_count, 1)
            finally:
                analyzer.close()

    def test_idle_unload_respects_default_30_second_threshold(self):
        fake_clock = FakeClock()

        with (
            patch("image_read.model_service.load_model", return_value=("model-1", "processor-1")),
            patch("image_read.model_service.download_image", return_value=object()),
            patch("image_read.model_service.run_inference", return_value=RAW_RESPONSE),
        ):
            analyzer = QwenImageAnalyzer(
                model_path=Path("/tmp/fake-model"),
                idle_check_interval_seconds=999,
                time_fn=fake_clock.time,
                gc_collect_fn=lambda: None,
                cuda_empty_cache_fn=lambda: None,
                start_idle_monitor=False,
            )
            try:
                analyzer.analyze("https://example.com/image.jpg", "prompt")

                fake_clock.advance(29)
                self.assertFalse(analyzer._maybe_unload_idle_model())
                self.assertIsNotNone(analyzer._model)
                self.assertIsNotNone(analyzer._processor)

                fake_clock.advance(2)
                self.assertTrue(analyzer._maybe_unload_idle_model())
                self.assertIsNone(analyzer._model)
                self.assertIsNone(analyzer._processor)
            finally:
                analyzer.close()

    def test_background_monitor_unloads_model_after_idle_timeout(self):
        gc_calls = []
        cache_calls = []

        with (
            patch("image_read.model_service.load_model", return_value=("model-1", "processor-1")),
            patch("image_read.model_service.download_image", return_value=object()),
            patch("image_read.model_service.run_inference", return_value=RAW_RESPONSE),
        ):
            analyzer = QwenImageAnalyzer(
                model_path=Path("/tmp/fake-model"),
                idle_unload_seconds=0.05,
                idle_check_interval_seconds=0.01,
                gc_collect_fn=lambda: gc_calls.append("gc"),
                cuda_empty_cache_fn=lambda: cache_calls.append("cache"),
            )
            try:
                analyzer.analyze("https://example.com/image.jpg", "prompt")

                deadline = time.time() + 1.0
                while analyzer._model is not None and time.time() < deadline:
                    time.sleep(0.02)

                self.assertIsNone(analyzer._model)
                self.assertIsNone(analyzer._processor)
                self.assertEqual(gc_calls, ["gc"])
                self.assertEqual(cache_calls, ["cache"])
            finally:
                analyzer.close()

    def test_idle_unload_removes_accelerate_hooks_before_cleanup(self):
        fake_clock = FakeClock()
        model = type("FakeModel", (), {})()
        model._hf_hook = object()
        processor = object()
        hook_calls = []

        with patch(
            "image_read.model_service.remove_hook_from_module",
            side_effect=lambda module, recurse: hook_calls.append((module, recurse)),
        ):
            analyzer = QwenImageAnalyzer(
                idle_unload_seconds=30,
                idle_check_interval_seconds=999,
                time_fn=fake_clock.time,
                gc_collect_fn=lambda: None,
                cuda_empty_cache_fn=lambda: None,
                start_idle_monitor=False,
            )
            try:
                analyzer._model = model
                analyzer._processor = processor
                analyzer._last_used_at = fake_clock.time()

                fake_clock.advance(31)
                self.assertTrue(analyzer._maybe_unload_idle_model())
                self.assertEqual(hook_calls, [(model, True)])
            finally:
                analyzer.close()

    def test_default_cuda_empty_cache_clears_cublas_workspaces(self):
        with (
            patch("image_read.model_service.torch.cuda.is_available", return_value=True),
            patch("image_read.model_service.torch.cuda.empty_cache") as empty_cache_mock,
            patch("image_read.model_service.torch._C._cuda_clearCublasWorkspaces") as clear_cublas_mock,
        ):
            analyzer = QwenImageAnalyzer(start_idle_monitor=False)
            try:
                analyzer._default_cuda_empty_cache()
                self.assertEqual(empty_cache_mock.call_count, 2)
                clear_cublas_mock.assert_called_once_with()
            finally:
                analyzer.close()

    def test_idle_unload_runs_gc_after_local_model_refs_are_released(self):
        fake_clock = FakeClock()
        model = RefableArtifact()
        processor = RefableArtifact()
        model_ref = weakref.ref(model)
        processor_ref = weakref.ref(processor)
        gc_states = []

        analyzer = QwenImageAnalyzer(
            idle_unload_seconds=30,
            idle_check_interval_seconds=999,
            time_fn=fake_clock.time,
            gc_collect_fn=lambda: gc_states.append((model_ref() is None, processor_ref() is None)),
            cuda_empty_cache_fn=lambda: None,
            start_idle_monitor=False,
        )
        try:
            analyzer._model = model
            analyzer._processor = processor
            analyzer._last_used_at = fake_clock.time()
            del model
            del processor

            fake_clock.advance(31)
            self.assertTrue(analyzer._maybe_unload_idle_model())
            self.assertEqual(gc_states, [(True, True)])
        finally:
            analyzer.close()

    def test_close_runs_gc_after_local_model_refs_are_released(self):
        model = RefableArtifact()
        processor = RefableArtifact()
        model_ref = weakref.ref(model)
        processor_ref = weakref.ref(processor)
        gc_states = []

        analyzer = QwenImageAnalyzer(
            gc_collect_fn=lambda: gc_states.append((model_ref() is None, processor_ref() is None)),
            cuda_empty_cache_fn=lambda: None,
            start_idle_monitor=False,
        )
        analyzer._model = model
        analyzer._processor = processor
        del model
        del processor

        analyzer.close()

        self.assertEqual(gc_states, [(True, True)])

    def test_analyze_reloads_model_after_idle_unload(self):
        fake_clock = FakeClock()

        with (
            patch(
                "image_read.model_service.load_model",
                side_effect=[("model-1", "processor-1"), ("model-2", "processor-2")],
            ) as load_model_mock,
            patch("image_read.model_service.download_image", return_value=object()),
            patch("image_read.model_service.run_inference", return_value=RAW_RESPONSE) as run_inference_mock,
        ):
            analyzer = QwenImageAnalyzer(
                model_path=Path("/tmp/fake-model"),
                idle_unload_seconds=180,
                idle_check_interval_seconds=999,
                time_fn=fake_clock.time,
                gc_collect_fn=lambda: None,
                cuda_empty_cache_fn=lambda: None,
                start_idle_monitor=False,
            )
            try:
                analyzer.analyze("https://example.com/image-1.jpg", "prompt-1")
                fake_clock.advance(181)
                analyzer._maybe_unload_idle_model()

                analyzer.analyze("https://example.com/image-2.jpg", "prompt-2")

                self.assertEqual(load_model_mock.call_count, 2)
                self.assertEqual(run_inference_mock.call_args_list[0].args[0], "model-1")
                self.assertEqual(run_inference_mock.call_args_list[1].args[0], "model-2")
            finally:
                analyzer.close()


if __name__ == "__main__":
    unittest.main()
