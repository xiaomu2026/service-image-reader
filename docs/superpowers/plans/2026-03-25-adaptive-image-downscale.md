# Adaptive Image Downscale Implementation Plan

> **For agentic workers:** REQUIRED: Use superpowers:subagent-driven-development (if subagents available) or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Retry inference with smaller in-memory image sizes at `640` and then `320` when CUDA OOM or empty-JSON parsing still occurs after the initial `1280` pass.

**Architecture:** Keep the initial download path capped at `1280`, then have the analyzer retry the same request on progressively smaller in-memory images derived from the downloaded PIL image. Never write retry images to disk, and never upscale images that are already smaller than the requested max edge.

**Tech Stack:** Python, unittest, PIL, PyTorch, transformers

---

## Chunk 1: Adaptive Retry Sizes

### Task 1: Add failing tests for retry size progression

**Files:**
- Modify: `tests/test_model_service.py`

- [ ] **Step 1: Write the failing test**

```python
def test_analyze_retries_with_640_then_320_images_after_retryable_failures():
    ...
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH=/home/xiaomu venv/bin/python -m unittest tests.test_model_service.ModelServiceTests.test_analyze_retries_with_640_then_320_images_after_retryable_failures`
Expected: FAIL because the analyzer currently only retries once.

- [ ] **Step 3: Write minimal implementation**

```python
for image in [base_image, resize(base_image, 640), resize(base_image, 320)]:
    ...
```

- [ ] **Step 4: Run test to verify it passes**

Run: `PYTHONPATH=/home/xiaomu venv/bin/python -m unittest tests.test_model_service.ModelServiceTests.test_analyze_retries_with_640_then_320_images_after_retryable_failures`
Expected: PASS

### Task 2: Add failing tests for no-upscale resizing

**Files:**
- Modify: `tests/test_sample_image_analyzer.py`

- [ ] **Step 1: Write the failing tests**

```python
def test_resize_image_for_inference_does_not_upscale_smaller_images():
    ...

def test_resize_image_for_inference_downscales_to_requested_edge():
    ...
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `PYTHONPATH=/home/xiaomu venv/bin/python -m unittest tests.test_sample_image_analyzer.SampleImageAnalyzerTests.test_resize_image_for_inference_does_not_upscale_smaller_images tests.test_sample_image_analyzer.SampleImageAnalyzerTests.test_resize_image_for_inference_downscales_to_requested_edge`
Expected: FAIL until helper behavior is covered explicitly.

- [ ] **Step 3: Write minimal implementation**

```python
if longest_edge <= max_edge:
    return image
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `PYTHONPATH=/home/xiaomu venv/bin/python -m unittest tests.test_sample_image_analyzer.SampleImageAnalyzerTests.test_resize_image_for_inference_does_not_upscale_smaller_images tests.test_sample_image_analyzer.SampleImageAnalyzerTests.test_resize_image_for_inference_downscales_to_requested_edge`
Expected: PASS

### Task 3: Verify relevant suite

**Files:**
- Test: `tests/test_model_service.py`
- Test: `tests/test_sample_image_analyzer.py`

- [ ] **Step 1: Run targeted module tests**

Run: `PYTHONPATH=/home/xiaomu venv/bin/python -m unittest tests.test_model_service tests.test_sample_image_analyzer`
Expected: PASS
