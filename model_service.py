import gc
import logging
import os
import threading
import time
from pathlib import Path
from typing import Callable

import torch
from accelerate.hooks import remove_hook_from_module

from image_read.sample_image_analyzer import (
    DEFAULT_MODEL_PATH,
    download_image,
    load_model,
    run_inference,
)

LOGGER = logging.getLogger(__name__)


class QwenImageAnalyzer:
    def __init__(
        self,
        model_path: str | Path | None = None,
        idle_unload_seconds: float = 30.0,
        idle_check_interval_seconds: float = 5.0,
        time_fn: Callable[[], float] | None = None,
        gc_collect_fn: Callable[[], int | None] | None = None,
        cuda_empty_cache_fn: Callable[[], None] | None = None,
        start_idle_monitor: bool = True,
    ):
        resolved_model_path = (
            model_path
            or os.getenv("IMAGE_READ_MODEL_PATH")
            or os.getenv("VIDEO_READ_MODEL_PATH")
            or DEFAULT_MODEL_PATH
        )
        self.model_path = Path(resolved_model_path)
        self._model = None
        self._processor = None
        self._lock = threading.RLock()
        self._idle_unload_seconds = idle_unload_seconds
        self._idle_check_interval_seconds = idle_check_interval_seconds
        self._time_fn = time_fn or time.monotonic
        self._gc_collect_fn = gc_collect_fn or gc.collect
        self._cuda_empty_cache_fn = cuda_empty_cache_fn or self._default_cuda_empty_cache
        self._active_inferences = 0
        self._last_used_at: float | None = None
        self._stop_event = threading.Event()
        self._monitor_thread: threading.Thread | None = None
        if start_idle_monitor and idle_unload_seconds > 0:
            self._monitor_thread = threading.Thread(
                target=self._monitor_idle_unload,
                name="image-read-model-idle-monitor",
                daemon=True,
            )
            self._monitor_thread.start()

    def _ensure_loaded(self) -> None:
        if self._model is not None and self._processor is not None:
            return
        with self._lock:
            if self._model is None or self._processor is None:
                LOGGER.info("Loading image model from %s", self.model_path)
                self._model, self._processor = load_model(self.model_path)

    def _default_cuda_empty_cache(self) -> None:
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            clear_cublas_workspaces = getattr(torch._C, "_cuda_clearCublasWorkspaces", None)
            if callable(clear_cublas_workspaces):
                clear_cublas_workspaces()
            cufft_plan_cache = getattr(getattr(torch.backends, "cuda", None), "cufft_plan_cache", None)
            if hasattr(cufft_plan_cache, "clear"):
                cufft_plan_cache.clear()
            torch.cuda.empty_cache()

    def _mark_inference_started(self) -> None:
        with self._lock:
            self._active_inferences += 1
            self._last_used_at = self._time_fn()

    def _mark_inference_finished(self) -> None:
        with self._lock:
            self._active_inferences -= 1
            self._last_used_at = self._time_fn()

    def _prepare_loaded_artifacts_for_release(self, model) -> None:
        if hasattr(model, "_hf_hook") or hasattr(model, "_old_forward"):
            remove_hook_from_module(model, recurse=True)

    def _monitor_idle_unload(self) -> None:
        while not self._stop_event.wait(self._idle_check_interval_seconds):
            self._maybe_unload_idle_model()

    def maybe_unload_idle_model(self) -> bool:
        return self._maybe_unload_idle_model()

    def _maybe_unload_idle_model(self) -> bool:
        with self._lock:
            if self._model is None or self._processor is None:
                return False
            if self._active_inferences > 0:
                return False
            if self._last_used_at is None:
                return False
            if self._time_fn() - self._last_used_at < self._idle_unload_seconds:
                return False
            model = self._model
            processor = self._processor
            self._model = None
            self._processor = None

        LOGGER.info("Unloading idle image model after %.1f seconds", self._idle_unload_seconds)
        self._prepare_loaded_artifacts_for_release(model)
        del model
        del processor
        self._gc_collect_fn()
        self._cuda_empty_cache_fn()
        return True

    def close(self) -> None:
        self._stop_event.set()
        if self._monitor_thread is not None:
            self._monitor_thread.join(timeout=1)
        with self._lock:
            model = self._model
            processor = self._processor
            self._model = None
            self._processor = None
            self._active_inferences = 0
        if model is not None or processor is not None:
            if model is not None:
                self._prepare_loaded_artifacts_for_release(model)
            del model
            del processor
            self._gc_collect_fn()
            self._cuda_empty_cache_fn()
        else:
            self._gc_collect_fn()
            self._cuda_empty_cache_fn()

    def analyze(self, image_url: str, prompt: str | None):
        if not prompt or not prompt.strip():
            raise ValueError("prompt is required")
        self._mark_inference_started()
        try:
            self._ensure_loaded()
            image = download_image(image_url)
            return run_inference(
                self._model,
                self._processor,
                image,
                prompt.strip(),
            )
        finally:
            self._mark_inference_finished()
