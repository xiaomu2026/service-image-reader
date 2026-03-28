# GPU Cleanup Retry Implementation Plan

> **For agentic workers:** REQUIRED: Use superpowers:subagent-driven-development (if subagents available) or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Retry a failed inference once after cleaning request-scoped tensors and PyTorch cache when the failure is CUDA OOM or an empty JSON parse.

**Architecture:** Keep the loaded model resident, but make the inference path explicitly release request-scoped tensors in a `finally` block. Add analyzer-level retry logic that detects the two target errors, runs cleanup without unloading the model, and retries the same request once on the existing model instance.

**Tech Stack:** Python, unittest, PyTorch, transformers

---

## Chunk 1: Cleanup And Retry

### Task 1: Add regression tests for retry behavior

**Files:**
- Modify: `tests/test_model_service.py`

- [ ] **Step 1: Write the failing tests**

```python
def test_analyze_retries_once_after_cuda_oom_cleanup():
    ...

def test_analyze_retries_once_after_empty_json_cleanup():
    ...
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv/bin/python -m pytest tests/test_model_service.py -k "retry_once_after" -v`
Expected: FAIL because the analyzer currently surfaces the first exception and does not retry.

- [ ] **Step 3: Write minimal implementation**

```python
try:
    raw_response = run_inference(...)
except Exception as exc:
    if should_retry(exc):
        cleanup_request_state()
        raw_response = run_inference(...)
    else:
        raise
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/bin/python -m pytest tests/test_model_service.py -k "retry_once_after" -v`
Expected: PASS

### Task 2: Make inference cleanup explicit

**Files:**
- Modify: `sample_image_analyzer.py`
- Modify: `tests/test_sample_image_analyzer.py`

- [ ] **Step 1: Write the failing test**

```python
def test_run_inference_releases_request_scoped_tensors_on_error():
    ...
```

- [ ] **Step 2: Run test to verify it fails**

Run: `venv/bin/python -m pytest tests/test_sample_image_analyzer.py -k "releases_request_scoped_tensors" -v`
Expected: FAIL because the current implementation does not explicitly clear request-scoped tensors.

- [ ] **Step 3: Write minimal implementation**

```python
inputs = None
generated_ids = None
trimmed_ids = None
try:
    ...
finally:
    del generated_ids
    del trimmed_ids
    del inputs
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv/bin/python -m pytest tests/test_sample_image_analyzer.py -k "releases_request_scoped_tensors" -v`
Expected: PASS

### Task 3: Verify the full relevant suite

**Files:**
- Test: `tests/test_model_service.py`
- Test: `tests/test_sample_image_analyzer.py`

- [ ] **Step 1: Run targeted module tests**

Run: `venv/bin/python -m pytest tests/test_model_service.py tests/test_sample_image_analyzer.py -v`
Expected: PASS
