# Image Read Idle Model Unload Implementation Plan

> **For agentic workers:** REQUIRED: Use superpowers:subagent-driven-development (if subagents available) or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Release GPU memory automatically when the image analyzer has been idle for 3 minutes, while preserving lazy load and reload on the next request.

**Architecture:** Keep the current singleton analyzer object, but track in-flight inference count and last-use timestamps inside `QwenImageAnalyzer`. A lightweight background thread will unload the model only when idle timeout has passed and no inference is active, so the next request reuses the existing lazy-load path.

**Tech Stack:** Python 3.12, unittest, threading, gc, torch

---

## Chunk 1: Tests

### Task 1: Add analyzer idle unload tests

**Files:**
- Create: `tests/test_model_service.py`
- Modify: `model_service.py`

- [ ] Step 1: Write a failing test for lazy load and reuse behavior.
- [ ] Step 2: Run the new test file and verify the idle unload test fails for the expected reason.
- [ ] Step 3: Write a failing test for unloading after the idle timeout with no active inference.
- [ ] Step 4: Run the test file again and verify the new failure is caused by missing unload behavior.
- [ ] Step 5: Write a failing test for reloading on the next request after unload.
- [ ] Step 6: Run the test file again and verify the new failure is caused by missing reload behavior.

## Chunk 2: Implementation

### Task 2: Implement idle timeout unload in the analyzer

**Files:**
- Modify: `model_service.py`

- [ ] Step 1: Add configurable idle timeout and idle check interval to `QwenImageAnalyzer`.
- [ ] Step 2: Track last-use timestamp and active inference count around `analyze`.
- [ ] Step 3: Add a background monitor thread that unloads the model only when idle timeout has elapsed and active inference count is zero.
- [ ] Step 4: Release references and clear CUDA cache during unload.
- [ ] Step 5: Ensure the existing lazy-load path reloads the model on the next request.

## Chunk 3: Verification

### Task 3: Verify tests and behavior

**Files:**
- Test: `tests/test_model_service.py`
- Test: `tests/test_api.py`
- Test: `tests/test_job_queue.py`
- Test: `tests/test_sample_image_analyzer.py`

- [ ] Step 1: Run `python3 -m pytest tests/test_model_service.py -v` and confirm all new tests pass.
- [ ] Step 2: Run `python3 -m pytest tests -v` and confirm the full suite still passes.
- [ ] Step 3: Review `nvidia-smi` expectations in the final summary: memory remains allocated during activity and is released after 3 minutes of idleness.
