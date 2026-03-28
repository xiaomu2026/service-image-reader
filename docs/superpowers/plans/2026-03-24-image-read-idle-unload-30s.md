# Image Read Idle Unload 30 Seconds Implementation Plan

> **For agentic workers:** REQUIRED: Use superpowers:subagent-driven-development (if subagents available) or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Change the image-read service so the model unloads after 30 seconds of idleness instead of 180 seconds, and verify the running service follows that behavior.

**Architecture:** Keep the existing background idle monitor in `QwenImageAnalyzer` and reduce the default unload threshold to 30 seconds. Preserve explicit constructor overrides for tests, and verify both unit-test behavior and live service behavior after restart.

**Tech Stack:** Python, FastAPI, unittest, Docker Compose, PyTorch

---

## Chunk 1: Default Idle Threshold

### Task 1: Update the default timeout behavior

**Files:**
- Modify: `model_service.py`
- Test: `tests/test_model_service.py`

- [ ] **Step 1: Write the failing test**

Add a test that instantiates `QwenImageAnalyzer` with default arguments and asserts `_idle_unload_seconds == 30.0`.

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=/home/xiaomu ./venv/bin/python -m unittest tests.test_model_service.ModelServiceTests.test_default_idle_unload_timeout_is_30_seconds -v`

Expected: FAIL because the current default remains `180.0`.

- [ ] **Step 3: Write minimal implementation**

Change the `idle_unload_seconds` default in `QwenImageAnalyzer.__init__` from `180.0` to `30.0`.

- [ ] **Step 4: Run test to verify it passes**

Run: `PYTHONPATH=/home/xiaomu ./venv/bin/python -m unittest tests.test_model_service.ModelServiceTests.test_default_idle_unload_timeout_is_30_seconds -v`

Expected: PASS.

## Chunk 2: Regression Coverage

### Task 2: Keep idle unload behavior covered

**Files:**
- Modify: `tests/test_model_service.py`

- [ ] **Step 1: Write the failing test**

Add a focused test that uses `idle_unload_seconds=30` with the fake clock and verifies `_maybe_unload_idle_model()` returns `False` before 30 seconds and `True` after 30 seconds.

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=/home/xiaomu ./venv/bin/python -m unittest tests.test_model_service.ModelServiceTests.test_idle_unload_respects_30_second_threshold -v`

Expected: FAIL before implementation or before updating test expectations.

- [ ] **Step 3: Write minimal implementation**

Adjust code only if needed after the failing test exposes a real mismatch. Avoid broader refactors.

- [ ] **Step 4: Run test to verify it passes**

Run: `PYTHONPATH=/home/xiaomu ./venv/bin/python -m unittest tests.test_model_service.ModelServiceTests.test_idle_unload_respects_30_second_threshold -v`

Expected: PASS.

## Chunk 3: Verification

### Task 3: Verify unit tests and live service behavior

**Files:**
- Modify: `docker-compose.yml` only if configuration needs an explicit environment override

- [ ] **Step 1: Run the focused test file**

Run: `PYTHONPATH=/home/xiaomu ./venv/bin/python -m unittest tests.test_model_service -v`

Expected: PASS.

- [ ] **Step 2: Run the full test suite**

Run: `PYTHONPATH=/home/xiaomu ./venv/bin/python -m unittest discover -s tests -v`

Expected: PASS.

- [ ] **Step 3: Restart the service**

Run: `sudo docker compose restart image-read-api`

- [ ] **Step 4: Verify runtime health and GPU release**

Run health check, inspect `nvidia-smi`, and confirm that once there are no active tasks, GPU memory drops back down after roughly 30 seconds of idleness.
