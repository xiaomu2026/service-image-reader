import multiprocessing
import os
import threading
import uuid
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any, Callable


ROOT_DIR = Path(__file__).resolve().parent
# Keep this fallback in sync with sample_image_analyzer.DEFAULT_MODEL_PATH;
# this module must not import it directly because it stays torch-free for the
# main API process.
DEFAULT_MODEL_PATH = Path(
    os.getenv("IMAGE_READ_MODEL_PATH")
    or os.getenv("VIDEO_READ_MODEL_PATH")
    or (ROOT_DIR / "models" / "qwen3-vl-4b")
)
DEFAULT_WORKER_IDLE_SECONDS = float(os.getenv("IMAGE_READ_WORKER_IDLE_SECONDS", "10"))
DEFAULT_RESPONSE_TIMEOUT_SECONDS = float(os.getenv("IMAGE_READ_WORKER_RESPONSE_TIMEOUT_SECONDS", "900"))


def run_qwen_gpu_worker(
    connection: Connection,
    model_path: str,
    idle_worker_seconds: float,
) -> None:
    analyzer = None
    try:
        from image_read.model_service import QwenImageAnalyzer

        analyzer = QwenImageAnalyzer(
            model_path=Path(model_path),
            idle_unload_seconds=0,
            start_idle_monitor=False,
        )
        while True:
            wait_timeout = None if idle_worker_seconds <= 0 else idle_worker_seconds
            if not connection.poll(wait_timeout):
                break
            try:
                message = connection.recv()
            except EOFError:
                break

            if not isinstance(message, dict):
                continue

            message_type = message.get("type")
            if message_type == "shutdown":
                break

            if message_type != "analyze":
                connection.send(
                    {
                        "type": "error",
                        "id": message.get("id"),
                        "error": f"unsupported_message_type:{message_type}",
                    }
                )
                continue

            request_id = message.get("id")
            try:
                result_text = analyzer.analyze(
                    str(message["image_url"]),
                    str(message["prompt"]),
                )
            except Exception as exc:
                connection.send({"type": "error", "id": request_id, "error": str(exc)})
                continue

            connection.send({"type": "result", "id": request_id, "result_text": str(result_text)})
    finally:
        if analyzer is not None:
            analyzer.close()
        connection.close()


class SubprocessQwenImageAnalyzer:
    def __init__(
        self,
        model_path: str | Path | None = None,
        idle_worker_seconds: float = DEFAULT_WORKER_IDLE_SECONDS,
        response_timeout_seconds: float = DEFAULT_RESPONSE_TIMEOUT_SECONDS,
        process_context=None,
        worker_target: Callable[[Connection, str, float], None] = run_qwen_gpu_worker,
    ):
        self.model_path = Path(model_path or DEFAULT_MODEL_PATH)
        self._idle_worker_seconds = idle_worker_seconds
        self._response_timeout_seconds = response_timeout_seconds
        self._process_context = process_context or multiprocessing.get_context("spawn")
        self._worker_target = worker_target
        self._lock = threading.RLock()
        self._process = None
        self._connection: Connection | None = None

    def _cleanup_dead_worker_locked(self) -> bool:
        if self._process is None:
            return False
        if self._process.is_alive():
            return False
        self._process.join(timeout=0)
        self._process.close()
        self._process = None
        if self._connection is not None:
            self._connection.close()
            self._connection = None
        return True

    def _discard_worker_locked(self) -> None:
        process = self._process
        connection = self._connection
        self._process = None
        self._connection = None

        if connection is not None:
            connection.close()
        if process is not None:
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)
            else:
                process.join(timeout=0)
            process.close()

    def _ensure_worker_locked(self) -> None:
        self._cleanup_dead_worker_locked()
        if self._process is not None and self._connection is not None:
            return

        parent_connection, child_connection = self._process_context.Pipe()
        process = self._process_context.Process(
            target=self._worker_target,
            args=(child_connection, str(self.model_path), self._idle_worker_seconds),
            name="image-read-gpu-worker",
            daemon=True,
        )
        process.start()
        child_connection.close()

        self._process = process
        self._connection = parent_connection

    def maybe_cleanup_worker(self) -> bool:
        with self._lock:
            return self._cleanup_dead_worker_locked()

    def get_worker_state(self) -> dict[str, Any]:
        with self._lock:
            self._cleanup_dead_worker_locked()
            pid = None if self._process is None else self._process.pid
            running = self._process is not None and self._process.is_alive()
            return {
                "mode": "subprocess",
                "running": running,
                "pid": pid if running else None,
                "idle_timeout_seconds": self._idle_worker_seconds,
                "response_timeout_seconds": self._response_timeout_seconds,
                "start_method": self._process_context.get_start_method(),
                "model_path": str(self.model_path),
            }

    def analyze(self, image_url: str, prompt: str | None):
        request_id = uuid.uuid4().hex
        with self._lock:
            self._ensure_worker_locked()
            assert self._connection is not None

            try:
                self._connection.send(
                    {
                        "type": "analyze",
                        "id": request_id,
                        "image_url": image_url,
                        "prompt": prompt,
                    }
                )
            except (BrokenPipeError, EOFError, OSError) as exc:
                self._discard_worker_locked()
                raise RuntimeError("gpu_worker_unavailable") from exc

            if not self._connection.poll(self._response_timeout_seconds):
                self._discard_worker_locked()
                raise TimeoutError(
                    f"gpu_worker_timeout_after_{self._response_timeout_seconds}_seconds"
                )

            try:
                response = self._connection.recv()
            except (BrokenPipeError, EOFError, OSError) as exc:
                self._discard_worker_locked()
                raise RuntimeError("gpu_worker_disconnected") from exc

            if not isinstance(response, dict) or response.get("id") != request_id:
                self._discard_worker_locked()
                raise RuntimeError("gpu_worker_protocol_error")

            if response.get("type") == "error":
                raise RuntimeError(str(response.get("error") or "gpu_worker_error"))

            if response.get("type") != "result":
                self._discard_worker_locked()
                raise RuntimeError("gpu_worker_protocol_error")

            return response.get("result_text", "")

    def close(self) -> None:
        with self._lock:
            process = self._process
            connection = self._connection
            self._process = None
            self._connection = None

            if connection is not None:
                try:
                    connection.send({"type": "shutdown"})
                except (BrokenPipeError, EOFError, OSError):
                    pass
                connection.close()

            if process is not None:
                process.join(timeout=5)
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=5)
                process.close()
