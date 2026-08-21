#!/usr/bin/env python3

import argparse
import json
import subprocess
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
DEFAULT_CASES_PATH = ROOT_DIR / "data" / "queue_benchmark_cases.json"
DEFAULT_OUTPUT_DIR = ROOT_DIR / "outputs"


def run(cmd: list[str]) -> str:
    return subprocess.check_output(cmd, text=True).strip()


def load_cases(cases_path: Path) -> tuple[str, list[dict[str, str]]]:
    payload = json.loads(cases_path.read_text(encoding="utf-8"))
    prompt = str(payload["prompt"]).strip()
    cases = []
    for case in payload["cases"]:
        cases.append(
            {
                "id": str(case["id"]).strip(),
                "image_url": str(case["image_url"]).strip(),
            }
        )
    return prompt, cases


def get_service_pid(service_name: str) -> int:
    return int(run(["systemctl", "--user", "show", "-p", "MainPID", "--value", service_name]))


def get_gpu_mem_by_pid() -> dict[int, int]:
    try:
        output = run(
            [
                "nvidia-smi",
                "--query-compute-apps=pid,used_memory",
                "--format=csv,noheader,nounits",
            ]
        )
    except subprocess.CalledProcessError:
        return {}

    if not output:
        return {}

    values: dict[int, int] = {}
    for line in output.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) >= 2 and parts[0].isdigit():
            try:
                values[int(parts[0])] = int(parts[1])
            except ValueError:
                continue
    return values


def get_gpu_mem_for_pid(pid: int) -> int:
    return get_gpu_mem_by_pid().get(pid, 0)


def list_descendant_pids(root_pid: int) -> list[int]:
    try:
        output = run(["ps", "-eo", "pid=,ppid="])
    except subprocess.CalledProcessError:
        return []

    children_by_parent: dict[int, list[int]] = {}
    for line in output.splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        pid_text, ppid_text = parts
        if not pid_text.isdigit() or not ppid_text.isdigit():
            continue
        pid = int(pid_text)
        ppid = int(ppid_text)
        children_by_parent.setdefault(ppid, []).append(pid)

    descendants: list[int] = []
    stack = list(children_by_parent.get(root_pid, []))
    while stack:
        pid = stack.pop()
        descendants.append(pid)
        stack.extend(children_by_parent.get(pid, []))
    descendants.sort()
    return descendants


def get_rss_kb_for_pid(pid: int) -> int:
    try:
        output = run(["ps", "-o", "rss=", "-p", str(pid)])
    except subprocess.CalledProcessError:
        return 0
    output = output.strip()
    return int(output) if output.isdigit() else 0


def http_json(method: str, base_url: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
    data = None
    headers: dict[str, str] = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(f"{base_url}{path}", data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=600) as response:
        body = response.read().decode("utf-8")
        return response.status, json.loads(body)


def wait_for_health(base_url: str, timeout_seconds: float) -> None:
    deadline = time.time() + timeout_seconds
    while True:
        try:
            status, body = http_json("GET", base_url, "/status")
            if status == 200 and body.get("status") == "ok":
                return
        except Exception:
            pass

        if time.time() >= deadline:
            raise TimeoutError(f"service health check did not become ready within {timeout_seconds} seconds")
        time.sleep(0.2)


def validate_result_text(result_text: str | None) -> dict[str, object]:
    if result_text is None:
        return {"valid": False, "reason": "missing_result_text"}
    if not isinstance(result_text, str):
        return {"valid": False, "reason": "invalid_result_text_type"}
    if not result_text.strip():
        return {"valid": False, "reason": "empty_result_text"}
    return {"valid": True, "reason": None}


def first_sample_at_or_after(samples: list[dict], target_time: float) -> dict | None:
    for sample in samples:
        if sample["t"] >= target_time:
            return sample
    return None


def max_in_window(samples: list[dict], start_time: float, end_time: float, field: str) -> int:
    values = [sample[field] for sample in samples if start_time <= sample["t"] <= end_time]
    return max(values) if values else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Benchmark the image reader job queue with multiple images.")
    parser.add_argument("--base-url", default="http://127.0.0.1:55010")
    parser.add_argument("--service-name", default="image-reader-api.service")
    parser.add_argument("--main-pid", type=int, default=None)
    parser.add_argument("--cases-file", type=Path, default=DEFAULT_CASES_PATH)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--poll-interval", type=float, default=0.5)
    parser.add_argument("--sample-interval", type=float, default=0.5)
    parser.add_argument("--idle-observe-seconds", type=float, default=75.0)
    parser.add_argument("--health-timeout", type=float, default=30.0)
    parser.add_argument("--release-threshold-mb", type=int, default=256)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    prompt, cases = load_cases(args.cases_file)
    wait_for_health(args.base_url, args.health_timeout)

    pid = args.main_pid or get_service_pid(args.service_name)
    start = time.monotonic()
    samples: list[dict[str, float | int]] = []
    stop_event = threading.Event()

    def sampler() -> None:
        while not stop_event.is_set():
            descendant_pids = list_descendant_pids(pid)
            gpu_mem_by_pid = get_gpu_mem_by_pid()
            worker_gpu_mb = sum(gpu_mem_by_pid.get(child_pid, 0) for child_pid in descendant_pids)
            samples.append(
                {
                    "t": round(time.monotonic() - start, 3),
                    "main_pid": pid,
                    "worker_pids": descendant_pids,
                    "main_gpu_mb": gpu_mem_by_pid.get(pid, 0),
                    "worker_gpu_mb": worker_gpu_mb,
                    "total_gpu_mb": gpu_mem_by_pid.get(pid, 0) + worker_gpu_mb,
                    "main_rss_kb": get_rss_kb_for_pid(pid),
                    "worker_rss_kb": sum(get_rss_kb_for_pid(child_pid) for child_pid in descendant_pids),
                    "gpu_owner_pids": sorted(
                        current_pid for current_pid in [pid, *descendant_pids] if gpu_mem_by_pid.get(current_pid, 0) > 0
                    ),
                }
            )
            time.sleep(args.sample_interval)

    sampler_thread = threading.Thread(target=sampler, name="queue-benchmark-sampler", daemon=True)
    sampler_thread.start()

    baseline_gpu_mem_by_pid = get_gpu_mem_by_pid()
    baseline_descendant_pids = list_descendant_pids(pid)
    baseline_main_gpu_mb = baseline_gpu_mem_by_pid.get(pid, 0)
    baseline_worker_gpu_mb = sum(
        baseline_gpu_mem_by_pid.get(child_pid, 0) for child_pid in baseline_descendant_pids
    )
    baseline_main_rss_kb = get_rss_kb_for_pid(pid)
    baseline_worker_rss_kb = sum(get_rss_kb_for_pid(child_pid) for child_pid in baseline_descendant_pids)

    records: list[dict[str, object]] = []
    pending_job_ids: set[str] = set()
    by_job_id: dict[str, dict[str, object]] = {}

    for case in cases:
        submit_started = time.monotonic()
        _, response = http_json(
            "POST",
            args.base_url,
            "/jobs",
            {"image_url": case["image_url"], "prompt": prompt},
        )
        submit_finished = time.monotonic()
        record = {
            "case_id": case["id"],
            "image_url": case["image_url"],
            "job_id": response["job_id"],
            "submit_seconds": round(submit_finished - submit_started, 3),
            "accepted_at": round(submit_finished - start, 3),
            "first_processing_at": None,
            "completed_at": None,
            "final_status": None,
            "error": None,
            "result_text": None,
            "result_validation": None,
            "poll_count": 0,
        }
        records.append(record)
        by_job_id[record["job_id"]] = record
        pending_job_ids.add(record["job_id"])

    while pending_job_ids:
        for job_id in list(pending_job_ids):
            poll_started = time.monotonic()
            _, payload = http_json("GET", args.base_url, f"/jobs/{job_id}")
            poll_finished = time.monotonic()
            job = payload["job"]
            record = by_job_id[job_id]
            record["poll_count"] = int(record["poll_count"]) + 1
            if job["status"] == "processing" and record["first_processing_at"] is None:
                record["first_processing_at"] = round(poll_finished - start, 3)
            if job["status"] in {"succeeded", "failed"}:
                record["completed_at"] = round(poll_finished - start, 3)
                record["final_status"] = job["status"]
                record["error"] = job["error"]
                record["result_text"] = job["result_text"]
                record["result_validation"] = validate_result_text(job["result_text"])
                pending_job_ids.remove(job_id)
        if pending_job_ids:
            time.sleep(args.poll_interval)

    completed_times = [float(record["completed_at"]) for record in records if record["completed_at"] is not None]
    last_completed_at = max(completed_times) if completed_times else 0.0

    while time.monotonic() - start < last_completed_at + args.idle_observe_seconds:
        time.sleep(args.poll_interval)

    stop_event.set()
    sampler_thread.join(timeout=2)

    peak_main_gpu_mb = max(int(sample["main_gpu_mb"]) for sample in samples)
    peak_worker_gpu_mb = max(int(sample["worker_gpu_mb"]) for sample in samples)
    peak_total_gpu_mb = max(int(sample["total_gpu_mb"]) for sample in samples)
    peak_main_rss_kb = max(int(sample["main_rss_kb"]) for sample in samples)
    peak_worker_rss_kb = max(int(sample["worker_rss_kb"]) for sample in samples)

    for record in records:
        accepted_at = float(record["accepted_at"])
        processing_at = record["first_processing_at"]
        completed_at = record["completed_at"]
        record["queue_wait_seconds"] = None if processing_at is None else round(float(processing_at) - accepted_at, 3)
        record["processing_seconds"] = (
            None
            if processing_at is None or completed_at is None
            else round(float(completed_at) - float(processing_at), 3)
        )
        record["total_seconds"] = None if completed_at is None else round(float(completed_at) - accepted_at, 3)
        if completed_at is not None:
            record["main_gpu_peak_mb_during_job"] = max_in_window(
                samples, accepted_at, float(completed_at), "main_gpu_mb"
            )
            record["worker_gpu_peak_mb_during_job"] = max_in_window(
                samples, accepted_at, float(completed_at), "worker_gpu_mb"
            )
            record["total_gpu_peak_mb_during_job"] = max_in_window(
                samples, accepted_at, float(completed_at), "total_gpu_mb"
            )
            record["main_rss_peak_mb_during_job"] = round(
                max_in_window(samples, accepted_at, float(completed_at), "main_rss_kb") / 1024,
                1,
            )
            record["worker_rss_peak_mb_during_job"] = round(
                max_in_window(samples, accepted_at, float(completed_at), "worker_rss_kb") / 1024,
                1,
            )
        else:
            record["main_gpu_peak_mb_during_job"] = 0
            record["worker_gpu_peak_mb_during_job"] = 0
            record["total_gpu_peak_mb_during_job"] = 0
            record["main_rss_peak_mb_during_job"] = 0.0
            record["worker_rss_peak_mb_during_job"] = 0.0

    release_sample = None
    for sample in samples:
        if sample["t"] >= last_completed_at + 8 and int(sample["worker_gpu_mb"]) <= args.release_threshold_mb:
            release_sample = sample
            break

    sample_30 = first_sample_at_or_after(samples, last_completed_at + 30)
    sample_35 = first_sample_at_or_after(samples, last_completed_at + 35)
    sample_60 = first_sample_at_or_after(samples, last_completed_at + 60)

    summary = {
        "service_name": args.service_name,
        "main_pid": pid,
        "cases_file": str(args.cases_file),
        "case_count": len(cases),
        "baseline_main_gpu_mb": baseline_main_gpu_mb,
        "baseline_worker_gpu_mb": baseline_worker_gpu_mb,
        "baseline_main_rss_mb": round(baseline_main_rss_kb / 1024, 1),
        "baseline_worker_rss_mb": round(baseline_worker_rss_kb / 1024, 1),
        "peak_main_gpu_mb": peak_main_gpu_mb,
        "peak_worker_gpu_mb": peak_worker_gpu_mb,
        "peak_total_gpu_mb": peak_total_gpu_mb,
        "peak_main_rss_mb": round(peak_main_rss_kb / 1024, 1),
        "peak_worker_rss_mb": round(peak_worker_rss_kb / 1024, 1),
        "idle_main_gpu_30s_mb": None if sample_30 is None else int(sample_30["main_gpu_mb"]),
        "idle_worker_gpu_30s_mb": None if sample_30 is None else int(sample_30["worker_gpu_mb"]),
        "idle_main_rss_30s_mb": None if sample_30 is None else round(int(sample_30["main_rss_kb"]) / 1024, 1),
        "idle_worker_rss_30s_mb": None if sample_30 is None else round(int(sample_30["worker_rss_kb"]) / 1024, 1),
        "idle_main_gpu_35s_mb": None if sample_35 is None else int(sample_35["main_gpu_mb"]),
        "idle_worker_gpu_35s_mb": None if sample_35 is None else int(sample_35["worker_gpu_mb"]),
        "idle_main_rss_35s_mb": None if sample_35 is None else round(int(sample_35["main_rss_kb"]) / 1024, 1),
        "idle_worker_rss_35s_mb": None if sample_35 is None else round(int(sample_35["worker_rss_kb"]) / 1024, 1),
        "idle_main_gpu_60s_mb": None if sample_60 is None else int(sample_60["main_gpu_mb"]),
        "idle_worker_gpu_60s_mb": None if sample_60 is None else int(sample_60["worker_gpu_mb"]),
        "idle_main_rss_60s_mb": None if sample_60 is None else round(int(sample_60["main_rss_kb"]) / 1024, 1),
        "idle_worker_rss_60s_mb": None if sample_60 is None else round(int(sample_60["worker_rss_kb"]) / 1024, 1),
        "gpu_released_after_last_completion_seconds": (
            None if release_sample is None else round(float(release_sample["t"]) - last_completed_at, 3)
        ),
        "gpu_release_sample": release_sample,
    }

    payload = {
        "timestamp": datetime.now().strftime("%Y%m%d_%H%M%S"),
        "base_url": args.base_url,
        "prompt": prompt,
        "summary": summary,
        "jobs": records,
        "samples": samples,
    }

    args.output_dir.mkdir(parents=True, exist_ok=True)
    output_path = args.output_dir / f"queue_benchmark_{payload['timestamp']}.json"
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({"output_path": str(output_path), "summary": summary, "jobs": records}, ensure_ascii=False))


if __name__ == "__main__":
    main()
