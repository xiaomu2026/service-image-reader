import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, HttpUrl

from image_read.job_queue import JobQueue, JobWorker
from image_read.model_service import QwenImageAnalyzer


DEFAULT_DB_PATH = Path(
    os.getenv("IMAGE_READ_DB_PATH")
    or os.getenv("VIDEO_READ_DB_PATH")
    or (Path(__file__).resolve().parent / "data" / "jobs.sqlite3")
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


def create_app(
    db_path: Path = DEFAULT_DB_PATH,
    analyzer=None,
    start_worker: bool = False,
) -> FastAPI:
    analyzer = analyzer or QwenImageAnalyzer()
    queue = JobQueue(db_path=db_path, analyzer=analyzer)
    worker = JobWorker(queue=queue)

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

    @app.get("/jobs/{job_id}", response_model=JobStatusResponse)
    def get_job(job_id: str):
        job = queue.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="job_not_found")
        return JobStatusResponse(job=job)

    @app.get("/progress", response_model=ProgressResponse)
    def progress():
        return ProgressResponse(progress=queue.get_progress())

    @app.get("/doc")
    def doc():
        return {
            "service": "service-image-reader",
            "description": "A generic queued image interpretation service. It forwards the image and prompt to the model and returns the model output as raw text without validating the output format.",
            "behavior": {
                "image_preprocessing": "The service downloads the image and resizes it so the longest edge is at most 640 pixels before inference.",
                "result_contract": "The service stores and returns the model output as raw text in job.result_text. Applications must validate JSON or any other schema themselves.",
                "failure_contract": "If inference fails, the job status becomes failed and the error text is returned in job.error.",
                "job_retention": "Completed jobs are deleted after they are older than 24 hours. The worker performs cleanup every 3 hours.",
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
                    "path": "/doc",
                    "description": "Returns this API description.",
                },
            ],
        }

    return app
