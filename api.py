import os
import uuid
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from PIL import Image
from pydantic import BaseModel, HttpUrl

from image_read.job_queue import JobQueue, JobWorker
from image_read.subprocess_analyzer import SubprocessQwenImageAnalyzer


DEFAULT_DB_PATH = Path(
    os.getenv("IMAGE_READ_DB_PATH")
    or os.getenv("VIDEO_READ_DB_PATH")
    or (Path(__file__).resolve().parent / "data" / "jobs.sqlite3")
)
DEFAULT_MAX_UPLOAD_BYTES = int(
    os.getenv("IMAGE_READ_MAX_UPLOAD_BYTES") or str(20 * 1024 * 1024)
)


class CreateJobRequest(BaseModel):
    image_url: HttpUrl
    prompt: str


class CreateJobResponse(BaseModel):
    job_id: str
    status: str


class JobStatusResponse(BaseModel):
    job: dict


class ProgressResponse(BaseModel):
    progress: dict


def _read_upload_content(file: UploadFile, max_bytes: int | None) -> bytes:
    if max_bytes is None:
        return file.file.read()
    if file.size is not None and file.size > max_bytes:
        raise HTTPException(status_code=413, detail="image_too_large")
    content = file.file.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise HTTPException(status_code=413, detail="image_too_large")
    return content


def _verify_image_bytes(content: bytes) -> None:
    try:
        with Image.open(BytesIO(content)) as image:
            image.verify()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="invalid_image") from exc


def create_app(
    db_path: Path = DEFAULT_DB_PATH,
    analyzer=None,
    start_worker: bool = False,
    max_upload_bytes: int | None = DEFAULT_MAX_UPLOAD_BYTES,
) -> FastAPI:
    analyzer = analyzer or SubprocessQwenImageAnalyzer()
    queue = JobQueue(db_path=db_path, analyzer=analyzer)
    worker = JobWorker(queue=queue)
    upload_dir = db_path.parent / "uploads"

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.queue = queue
        app.state.worker = worker
        if start_worker:
            worker.start()
        yield
        if start_worker:
            worker.stop()
        close = getattr(analyzer, "close", None)
        if callable(close):
            close()

    app = FastAPI(
        title="service-image-reader",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.get("/status")
    def status():
        return {"status": "ok"}

    @app.get("/health")
    def health():
        return status()

    @app.post("/jobs", response_model=CreateJobResponse, status_code=202)
    def create_job(request: CreateJobRequest):
        job_id = queue.enqueue(str(request.image_url), request.prompt)
        return CreateJobResponse(job_id=job_id, status="queued")

    @app.post("/jobs/upload", response_model=CreateJobResponse, status_code=202)
    def upload_job(prompt: str = Form(...), file: UploadFile = File(...)):
        content = _read_upload_content(file, max_upload_bytes)
        _verify_image_bytes(content)
        upload_dir.mkdir(parents=True, exist_ok=True)
        suffix = Path(file.filename or "").suffix
        upload_path = upload_dir / f"{uuid.uuid4().hex}{suffix}"
        upload_path.write_bytes(content)
        job_id = queue.enqueue(upload_path.resolve().as_uri(), prompt)
        return CreateJobResponse(job_id=job_id, status="queued")

    @app.get("/jobs/{job_id}", response_model=JobStatusResponse)
    def get_job(job_id: str):
        job = queue.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="job_not_found")
        return JobStatusResponse(job=job)

    @app.get("/progress", response_model=ProgressResponse)
    def progress():
        return ProgressResponse(progress=queue.get_progress())

    @app.get("/worker")
    def worker_state():
        get_worker_state = getattr(analyzer, "get_worker_state", None)
        if callable(get_worker_state):
            return {"worker": get_worker_state()}
        return {"worker": {"mode": "custom", "running": False}}

    @app.get("/doc")
    def doc():
        return {
            "service": "service-image-reader",
            "description": "A generic queued image interpretation service. It forwards the image and prompt to the model and returns the model output as raw text without validating the output format.",
            "behavior": {
                "image_preprocessing": "The service downloads the image (or loads an uploaded file stored with a file:// URL) and only downscales it if the longest edge exceeds 2560 pixels (IMAGE_READ_MAX_IMAGE_EDGE), so screenshots keep their native resolution for inference.",
                "result_contract": "The service stores and returns the model output as raw text in job.result_text. Applications must validate JSON or any other schema themselves.",
                "failure_contract": "If inference fails, the job status becomes failed and the error text is returned in job.error.",
                "runtime_architecture": "FastAPI and the SQLite queue stay in the main process. GPU inference runs Qwen3-VL-4B-Instruct with NF4 4-bit quantization inside a dedicated subprocess that is started on demand.",
                "gpu_worker_idle_shutdown": "If the GPU subprocess stays idle for 10 seconds after finishing a job, it exits completely so the process address space and GPU allocations are released together.",
                "job_retention": "Uploaded files referenced by file:// URLs are deleted as soon as their job completes (succeeded or failed). Completed job records are deleted after they are older than 24 hours; the worker performs cleanup every 3 hours.",
            },
            "endpoints": [
                {
                    "method": "GET",
                    "path": "/status",
                    "description": "Returns service health.",
                    "response_example": {"status": "ok"},
                },
                {
                    "method": "POST",
                    "path": "/jobs",
                    "description": "Queues one image interpretation job.",
                    "request_body": {
                        "image_url": "https://example.com/image.jpg",
                        "prompt": "Describe the image in Chinese and output JSON.",
                    },
                    "response_example": {"job_id": "<job-id>", "status": "queued"},
                },
                {
                    "method": "POST",
                    "path": "/jobs/upload",
                    "description": "Queues one image interpretation job with a directly uploaded image file. The file is stored locally and referenced with a file:// URL; polling and results work exactly like jobs created via POST /jobs.",
                    "content_type": "multipart/form-data",
                    "form_fields": {
                        "file": "binary image data",
                        "prompt": "instruction for the model",
                    },
                    "response_example": {"job_id": "<job-id>", "status": "queued"},
                    "errors": [
                        {"status": 400, "detail": "invalid_image", "reason": "the uploaded bytes are not a decodable image"},
                        {"status": 413, "detail": "image_too_large", "reason": "the upload exceeds IMAGE_READ_MAX_UPLOAD_BYTES (default 20 MB)"},
                    ],
                },
                {
                    "method": "GET",
                    "path": "/jobs/{job_id}",
                    "description": "Returns one job record, including raw model output in result_text when succeeded.",
                    "response_fields": [
                        "id",
                        "status",
                        "image_url",
                        "prompt",
                        "result_text",
                        "error",
                        "created_at",
                        "updated_at",
                    ],
                },
                {
                    "method": "GET",
                    "path": "/progress",
                    "description": "Returns queue counters.",
                    "response_fields": [
                        "total_jobs",
                        "queued_jobs",
                        "processing_jobs",
                        "succeeded_jobs",
                        "failed_jobs",
                        "completed_jobs",
                    ],
                },
                {
                    "method": "GET",
                    "path": "/worker",
                    "description": "Returns the current GPU worker subprocess state.",
                    "response_fields": [
                        "mode",
                        "running",
                        "pid",
                        "idle_timeout_seconds",
                        "model_path",
                    ],
                },
                {
                    "method": "GET",
                    "path": "/doc",
                    "description": "Returns this API description.",
                },
            ],
        }

    return app
