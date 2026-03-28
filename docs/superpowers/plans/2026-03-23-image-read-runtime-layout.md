# Image Read Runtime Layout Implementation Plan

> **For agentic workers:** REQUIRED: Use superpowers:subagent-driven-development (if subagents available) or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run the image-read API with a dependency-only Docker image while mounting code, models, and SQLite from the host, and document the API clearly.

**Architecture:** Keep Docker responsible only for CUDA runtime and Python dependencies. Mount the application source into the container so Python edits only need a container restart. Store all job state and results in a single SQLite file under a host-mounted `data/` directory.

**Tech Stack:** Docker Compose, NVIDIA CUDA runtime image, Python 3.10, FastAPI, SQLite, Cloudflared.

---

## Chunk 1: Runtime Layout

### Task 1: Switch compose to host-mounted code and data

**Files:**
- Modify: `docker-compose.yml`
- Modify: `Dockerfile`
- Modify: `.dockerignore`
- Modify: `.gitignore`

- [ ] Remove application source copy from the image build and keep only dependency installation.
- [ ] Mount the host code directory into the container at `/app/image_read`.
- [ ] Mount the host model directory into `/app/models`.
- [ ] Mount the host data directory into `/app/data`.
- [ ] Move the API port to an explicit five-digit localhost port.

### Task 2: Point runtime to SQLite-only persistence

**Files:**
- Modify: `api.py`
- Modify: `model_service.py` if path assumptions need cleanup
- Modify: `job_queue.py` if DB path handling needs cleanup

- [ ] Change the default DB path from `outputs/jobs.sqlite3` to `data/jobs.sqlite3`.
- [ ] Keep job results in `jobs.result_json`; do not emit result files.
- [ ] Preserve backward-compatible env var handling only where it is low-cost.

## Chunk 2: Documentation and Verification

### Task 3: Write clear operator docs

**Files:**
- Modify: `README.md`

- [ ] Explain when code changes require restart versus rebuild.
- [ ] Document local and public API base URLs.
- [ ] Document request and response formats with examples.
- [ ] Document SQLite storage location and what fields are stored.

### Task 4: Verify runtime behavior

**Files:**
- Test: `tests/test_api.py`
- Test: `tests/test_job_queue.py`
- Test: `tests/test_sample_image_analyzer.py`

- [ ] Run unit tests with the correct `PYTHONPATH`.
- [ ] Run `docker compose config`.
- [ ] Build the dependency image.
- [ ] Start the API container and verify `/health` on the new five-digit port.
