# Service Control Implementation Plan

> **For agentic workers:** REQUIRED: Use superpowers:subagent-driven-development (if subagents available) or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a new control service in `/home/xiaomu/service_control` that exposes fixed remote start/stop/status endpoints for `image-read-api.service` and `image-generate-api.service`, then run it and its Cloudflare tunnel as enabled user-level systemd services.

**Architecture:** Keep the control plane independent from the controlled APIs. Implement a small FastAPI app on `127.0.0.1:10005`, isolate all `systemctl --user` calls behind a whitelist-only `service_manager.py`, run the app via `service-control-api.service`, and expose it through a separate `service-control-cloudflared.service` that uses a token file under `~/.config/cloudflared/`.

**Tech Stack:** Python 3.12, FastAPI, unittest, systemd user services, cloudflared

---

## File Map

- Create: `/home/xiaomu/service_control/requirements.txt`
- Create: `/home/xiaomu/service_control/local.env.example`
- Create: `/home/xiaomu/service_control/api.py`
- Create: `/home/xiaomu/service_control/service_manager.py`
- Create: `/home/xiaomu/service_control/scripts/run_api.py`
- Create: `/home/xiaomu/service_control/deploy/systemd/service-control-api.service`
- Create: `/home/xiaomu/service_control/deploy/systemd/service-control-cloudflared.service`
- Create: `/home/xiaomu/service_control/tests/test_api.py`
- Create: `/home/xiaomu/service_control/tests/test_service_manager.py`
- Create: `/home/xiaomu/service_control/tests/test_systemd_units.py`
- Create: `/home/xiaomu/service_control/tests/__init__.py`
- Create: `/home/xiaomu/service_control/README.md`
- Create: `/home/xiaomu/.config/systemd/user/service-control-api.service` as a symlink to `/home/xiaomu/service_control/deploy/systemd/service-control-api.service`
- Create: `/home/xiaomu/.config/systemd/user/service-control-cloudflared.service` as a symlink to `/home/xiaomu/service_control/deploy/systemd/service-control-cloudflared.service`
- Create: `/home/xiaomu/.config/cloudflared/service-control.token`

## Chunk 1: Control Service Application

### Task 1: Create the project skeleton and service-manager tests

**Files:**
- Create: `/home/xiaomu/service_control/requirements.txt`
- Create: `/home/xiaomu/service_control/local.env.example`
- Create: `/home/xiaomu/service_control/tests/__init__.py`
- Create: `/home/xiaomu/service_control/tests/test_service_manager.py`

- [ ] **Step 1: Write the failing tests for the whitelist service manager**

```python
import unittest
from subprocess import CompletedProcess
from unittest.mock import Mock, call
from service_manager import ServiceManager


class ServiceManagerTests(unittest.TestCase):
    def setUp(self):
        self.fake_runner = Mock()
        self.manager = ServiceManager(runner=self.fake_runner)

    def test_status_all_reports_both_whitelisted_services(self):
        self.fake_runner.side_effect = [
            CompletedProcess(args=[], returncode=0, stdout="active\n", stderr=""),
            CompletedProcess(args=[], returncode=3, stdout="inactive\n", stderr=""),
        ]
        self.assertEqual(
            self.manager.get_all_statuses(),
            {
                "services": {
                    "image-reader": {
                        "service": "image-read-api.service",
                        "active_state": "active",
                    },
                    "image-generator": {
                        "service": "image-generate-api.service",
                        "active_state": "inactive",
                    },
                }
            },
        )

    def test_apply_action_runs_start_for_image_reader(self):
        self.fake_runner.side_effect = [
            CompletedProcess(args=[], returncode=0, stdout="", stderr=""),
            CompletedProcess(args=[], returncode=0, stdout="active\n", stderr=""),
        ]
        status_code, payload = self.manager.apply_action("image-reader", "turn-on")
        self.assertEqual(status_code, 200)
        self.assertEqual(payload["desired_state"], "active")
        self.assertEqual(payload["active_state"], "active")
        self.fake_runner.assert_has_calls([
            call(["systemctl", "--user", "start", "image-read-api.service"], capture_output=True, text=True),
            call(["systemctl", "--user", "is-active", "image-read-api.service"], capture_output=True, text=True),
        ])

    def test_apply_action_runs_stop_for_image_generator(self):
        self.fake_runner.side_effect = [
            CompletedProcess(args=[], returncode=0, stdout="", stderr=""),
            CompletedProcess(args=[], returncode=3, stdout="inactive\n", stderr=""),
        ]
        status_code, payload = self.manager.apply_action("image-generator", "turn-off")
        self.assertEqual(status_code, 200)
        self.assertEqual(payload["desired_state"], "inactive")
        self.assertEqual(payload["active_state"], "inactive")
        self.fake_runner.assert_has_calls([
            call(["systemctl", "--user", "stop", "image-generate-api.service"], capture_output=True, text=True),
            call(["systemctl", "--user", "is-active", "image-generate-api.service"], capture_output=True, text=True),
        ])

    def test_unknown_service_key_is_rejected_before_systemctl(self):
        with self.assertRaises(ValueError):
            self.manager.get_status("not-allowed")
        self.fake_runner.assert_not_called()

    def test_unknown_action_is_rejected_before_systemctl(self):
        with self.assertRaises(ValueError):
            self.manager.apply_action("image-reader", "restart")
        self.fake_runner.assert_not_called()

    def test_unknown_state_is_normalized(self):
        self.fake_runner.return_value = CompletedProcess(args=[], returncode=1, stdout="weird-state\n", stderr="")
        self.assertEqual(
            self.manager.get_status("image-reader"),
            {
                "service": "image-read-api.service",
                "active_state": "unknown",
            },
        )

    def test_transitional_states_are_preserved(self):
        for raw_state in ("activating", "deactivating"):
            with self.subTest(raw_state=raw_state):
                self.fake_runner.return_value = CompletedProcess(args=[], returncode=0, stdout=f"{raw_state}\n", stderr="")
                self.assertEqual(
                    self.manager.get_status("image-reader"),
                    {
                        "service": "image-read-api.service",
                        "active_state": raw_state,
                    },
                )
```

- [ ] **Step 2: Run the tests to verify they fail**

Run:

```bash
cd /home/xiaomu/service_control
python3 -m unittest tests.test_service_manager
```

Expected: FAIL because `service_manager.py` and the test fixtures do not exist yet.

- [ ] **Step 3: Add the minimal project skeleton**

Create:

```text
/home/xiaomu/service_control/
  tests/__init__.py
  tests/test_service_manager.py
  requirements.txt
  local.env.example
```

Put only the minimum dependencies in `requirements.txt`:

```text
fastapi
uvicorn
httpx
```

Put only explanatory comments in `local.env.example`:

```dotenv
# No runtime env vars are required by default.
# Store the Cloudflare tunnel token in:
# /home/xiaomu/.config/cloudflared/service-control.token
```

- [ ] **Step 4: Run the tests again to verify they still fail for the right reason**

Run:

```bash
cd /home/xiaomu/service_control
python3 -m unittest tests.test_service_manager
```

Expected: FAIL with `ModuleNotFoundError` or missing symbol errors for `service_manager`.

### Task 2: Implement the whitelist-only service manager

**Files:**
- Create: `/home/xiaomu/service_control/service_manager.py`
- Modify: `/home/xiaomu/service_control/tests/test_service_manager.py`

- [ ] **Step 1: Write one more failing test for action result shape**

Add these methods to `ServiceManagerTests`:

```python
def test_apply_action_returns_contract_fields(self):
    self.fake_runner.side_effect = [
        CompletedProcess(args=[], returncode=0, stdout="", stderr=""),
        CompletedProcess(args=[], returncode=0, stdout="active\n", stderr=""),
    ]
    status_code, result = self.manager.apply_action("image-reader", "turn-on")
    self.assertEqual(status_code, 200)
    self.assertEqual(
        result,
        {
            "ok": True,
            "service_key": "image-reader",
            "service": "image-read-api.service",
            "action": "turn-on",
            "desired_state": "active",
            "active_state": "active",
            "message": "service started",
        },
    )

def test_turn_off_failure_returns_503_and_stop_message(self):
    self.fake_runner.side_effect = [
        CompletedProcess(args=[], returncode=1, stdout="", stderr="permission denied"),
        CompletedProcess(args=[], returncode=3, stdout="inactive\n", stderr=""),
    ]
    status_code, result = self.manager.apply_action("image-generator", "turn-off")
    self.assertEqual(status_code, 503)
    self.assertEqual(result["message"], "systemctl stop failed")

def test_action_returns_503_when_final_state_does_not_match_desired_state(self):
    self.fake_runner.side_effect = [
        CompletedProcess(args=[], returncode=0, stdout="", stderr=""),
        CompletedProcess(args=[], returncode=0, stdout="active\n", stderr=""),
    ]
    status_code, result = self.manager.apply_action("image-generator", "turn-off")
    self.assertEqual(status_code, 503)
    self.assertEqual(
        result,
        {
            "ok": False,
            "service_key": "image-generator",
            "service": "image-generate-api.service",
            "action": "turn-off",
            "desired_state": "inactive",
            "active_state": "active",
            "message": "service did not reach desired state",
        },
    )

def test_action_returns_503_when_final_state_is_failed(self):
    self.fake_runner.side_effect = [
        CompletedProcess(args=[], returncode=0, stdout="", stderr=""),
        CompletedProcess(args=[], returncode=3, stdout="failed\n", stderr=""),
    ]
    status_code, result = self.manager.apply_action("image-reader", "turn-on")
    self.assertEqual(status_code, 503)
    self.assertEqual(
        result,
        {
            "ok": False,
            "service_key": "image-reader",
            "service": "image-read-api.service",
            "action": "turn-on",
            "desired_state": "active",
            "active_state": "failed",
            "message": "service entered failed state",
        },
    )
```

- [ ] **Step 2: Run the test module and verify it fails**

Run:

```bash
cd /home/xiaomu/service_control
python3 -m unittest tests.test_service_manager
```

Expected: FAIL because `ServiceManager` is not implemented.

- [ ] **Step 3: Write the minimal implementation**

Implement `service_manager.py` with:

```python
SERVICE_UNITS = {
    "image-reader": "image-read-api.service",
    "image-generator": "image-generate-api.service",
}
```

Implement small focused methods:

- `__init__(runner=subprocess.run)` stores an injectable command runner for tests
- `get_status(service_key)` returns one service status payload
- `get_all_statuses()` returns the exact `/status` payload shape from the spec
- `apply_action(service_key, action)` returns `(status_code, payload)`

Use `subprocess.run()` with fixed command shapes only:

```python
["systemctl", "--user", "start", unit]
["systemctl", "--user", "stop", unit]
["systemctl", "--user", "is-active", unit]
```

Reject any action outside:

```python
{"turn-on", "turn-off"}
```

before any `systemctl` call is attempted.

Reject any service key outside:

```python
{"image-reader", "image-generator"}
```

by raising `ValueError` before any `systemctl` call is attempted.

Normalize `is-active` output into the allowed values:

```python
{"active", "inactive", "failed", "activating", "deactivating", "unknown"}
```

Map anything else to `"unknown"`.

Implement the failure contract explicitly:

```python
return 503, {
    "ok": False,
    "service_key": service_key,
    "service": unit,
    "action": action,
    "desired_state": desired_state,
    "active_state": active_state,
    "message": f"systemctl {system_action} failed",
}
```

Use `503` whenever:

- `systemctl start/stop` returns non-zero
- the final `active_state` does not match `desired_state`
- the final `active_state` is `failed`

Use distinct failure messages for the non-command-error branches:

- `"service did not reach desired state"`
- `"service entered failed state"`

- [ ] **Step 4: Run the tests to verify they pass**

Run:

```bash
cd /home/xiaomu/service_control
python3 -m unittest tests.test_service_manager -v
```

Expected: PASS

### Task 3: Add API tests for the fixed routes

**Files:**
- Create: `/home/xiaomu/service_control/tests/test_api.py`
- Modify: `/home/xiaomu/service_control/service_manager.py`

- [ ] **Step 1: Install the app test dependencies into the project virtualenv**

Run:

```bash
cd /home/xiaomu/service_control
python3 -m venv venv
venv/bin/pip install -r requirements.txt
```

Expected: `fastapi`, `httpx`, and related test dependencies are available before the API test loop starts.

- [ ] **Step 2: Write failing API tests**

Cover:

```python
import unittest
from fastapi.testclient import TestClient
from api import create_app


class FakeManager:
    def __init__(self):
        self.fail_next = False

    def get_all_statuses(self):
        return {
            "services": {
                "image-reader": {
                    "service": "image-read-api.service",
                    "active_state": "active",
                },
                "image-generator": {
                    "service": "image-generate-api.service",
                    "active_state": "inactive",
                },
            }
        }

    def apply_action(self, service_key, action):
        if self.fail_next:
            self.fail_next = False
            return 503, {
                "ok": False,
                "service_key": service_key,
                "service": "image-read-api.service",
                "action": action,
                "desired_state": "active",
                "active_state": "failed",
                "message": "systemctl start failed",
            }
        return 200, {
            "ok": True,
            "service_key": service_key,
            "service": "image-read-api.service" if service_key == "image-reader" else "image-generate-api.service",
            "action": action,
            "desired_state": "active" if action == "turn-on" else "inactive",
            "active_state": "active" if action == "turn-on" else "inactive",
            "message": "service started" if action == "turn-on" else "service stopped",
        }


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.fake_manager = FakeManager()
        self.client = TestClient(create_app(manager=self.fake_manager))

    def test_health_returns_ok(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_status_returns_both_services(self):
        response = self.client.get("/status")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "services": {
                    "image-reader": {
                        "service": "image-read-api.service",
                        "active_state": "active",
                    },
                    "image-generator": {
                        "service": "image-generate-api.service",
                        "active_state": "inactive",
                    },
                }
            },
        )

    def test_all_control_routes_return_expected_contracts(self):
        cases = [
            ("/image-reader/turn-on", {
                "ok": True,
                "service_key": "image-reader",
                "service": "image-read-api.service",
                "action": "turn-on",
                "desired_state": "active",
                "active_state": "active",
                "message": "service started",
            }),
            ("/image-reader/turn-off", {
                "ok": True,
                "service_key": "image-reader",
                "service": "image-read-api.service",
                "action": "turn-off",
                "desired_state": "inactive",
                "active_state": "inactive",
                "message": "service stopped",
            }),
            ("/image-generator/turn-on", {
                "ok": True,
                "service_key": "image-generator",
                "service": "image-generate-api.service",
                "action": "turn-on",
                "desired_state": "active",
                "active_state": "active",
                "message": "service started",
            }),
            ("/image-generator/turn-off", {
                "ok": True,
                "service_key": "image-generator",
                "service": "image-generate-api.service",
                "action": "turn-off",
                "desired_state": "inactive",
                "active_state": "inactive",
                "message": "service stopped",
            }),
        ]
        for path, expected in cases:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), expected)

    def test_control_route_returns_503_when_manager_reports_failure(self):
        self.fake_manager.fail_next = True
        response = self.client.get("/image-reader/turn-on")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json(),
            {
                "ok": False,
                "service_key": "image-reader",
                "service": "image-read-api.service",
                "action": "turn-on",
                "desired_state": "active",
                "active_state": "failed",
                "message": "systemctl start failed",
            },
        )

    def test_unknown_route_returns_404(self):
        response = self.client.get("/not-found")
        self.assertEqual(response.status_code, 404)
```

- [ ] **Step 3: Run the API tests and verify they fail**

Run:

```bash
cd /home/xiaomu/service_control
python3 -m unittest tests.test_api
```

Expected: FAIL because `api.py` does not exist yet.

- [ ] **Step 4: Write the minimal FastAPI application**

Create `/home/xiaomu/service_control/api.py` with:

```python
from fastapi import FastAPI
from fastapi.responses import JSONResponse
```

Expose exactly:

```text
/health
/status
/image-reader/turn-on
/image-reader/turn-off
/image-generator/turn-on
/image-generator/turn-off
```

Inject `ServiceManager` through a `create_app(manager=None)` factory so tests can pass a fake manager.
Have the route handlers unpack `(status_code, payload)` from `manager.apply_action(service_key, action)` and return `JSONResponse(status_code=status_code, content=payload)`.

- [ ] **Step 5: Run the API tests to verify they pass**

Run:

```bash
cd /home/xiaomu/service_control
python3 -m unittest tests.test_api -v
```

Expected: PASS

- [ ] **Step 6: Run the full application test suite**

Run:

```bash
cd /home/xiaomu/service_control
python3 -m unittest discover -s tests -v
```

Expected: PASS

## Chunk 2: Runtime, systemd, and operational verification

### Task 4: Add launch entrypoint and systemd unit tests

**Files:**
- Create: `/home/xiaomu/service_control/scripts/run_api.py`
- Create: `/home/xiaomu/service_control/tests/test_systemd_units.py`

- [ ] **Step 1: Write failing tests for the user-level units**

Cover:

```python
import unittest
from pathlib import Path


class SystemdUnitTests(unittest.TestCase):
    def setUp(self):
        self.api_unit_path = Path("deploy/systemd/service-control-api.service")
        self.cloudflared_unit_path = Path("deploy/systemd/service-control-cloudflared.service")

    def test_api_unit_runs_run_api_py_from_service_control_directory(self):
        content = self.api_unit_path.read_text()
        self.assertIn("WorkingDirectory=/home/xiaomu/service_control", content)
        self.assertIn("Environment=PORT=10005", content)
        self.assertIn("ExecStart=/home/xiaomu/service_control/venv/bin/python /home/xiaomu/service_control/scripts/run_api.py", content)
        self.assertIn("Restart=always", content)

    def test_cloudflared_unit_depends_on_api_unit(self):
        content = self.cloudflared_unit_path.read_text()
        self.assertIn("After=network-online.target service-control-api.service", content)
        self.assertIn("Wants=network-online.target service-control-api.service", content)

    def test_cloudflared_unit_uses_token_file(self):
        content = self.cloudflared_unit_path.read_text()
        self.assertIn("ExecStart=/usr/bin/cloudflared tunnel --no-autoupdate --protocol http2 run --token-file /home/xiaomu/.config/cloudflared/service-control.token", content)
        self.assertIn("/home/xiaomu/.config/cloudflared/service-control.token", content)
        self.assertIn("Restart=always", content)
```

- [ ] **Step 2: Run the systemd unit tests and verify they fail**

Run:

```bash
cd /home/xiaomu/service_control
python3 -m unittest tests.test_systemd_units
```

Expected: FAIL because the unit files do not exist yet.

- [ ] **Step 3: Create the launch entrypoint**

Run:

```bash
mkdir -p /home/xiaomu/service_control/scripts
```

Create `/home/xiaomu/service_control/scripts/run_api.py` with a minimal entrypoint that inserts `/home/xiaomu/service_control` into `sys.path`, imports `create_app` from `api.py`, reads `PORT` from the environment with default `10005`, and runs Uvicorn bound to:

```python
host="127.0.0.1"
port=10005
```

- [ ] **Step 4: Run the tests again to verify they still fail on missing unit files**

Run:

```bash
cd /home/xiaomu/service_control
python3 -m unittest tests.test_systemd_units
```

Expected: FAIL with missing `deploy/systemd/service-control-*.service` files.

### Task 5: Implement user-level systemd units and docs

**Files:**
- Create: `/home/xiaomu/service_control/deploy/systemd/service-control-api.service`
- Create: `/home/xiaomu/service_control/deploy/systemd/service-control-cloudflared.service`
- Create: `/home/xiaomu/service_control/README.md`
- Modify: `/home/xiaomu/service_control/tests/test_systemd_units.py`

- [ ] **Step 1: Add one more failing test for `WantedBy=default.target`**

Add this method to `SystemdUnitTests`:

```python
def test_both_units_are_enabled_from_default_target(self):
    api_content = self.api_unit_path.read_text()
    cloudflared_content = self.cloudflared_unit_path.read_text()
    self.assertIn("WantedBy=default.target", api_content)
    self.assertIn("WantedBy=default.target", cloudflared_content)
```

- [ ] **Step 2: Run the unit tests and verify they fail**

Run:

```bash
cd /home/xiaomu/service_control
python3 -m unittest tests.test_systemd_units
```

Expected: FAIL because the unit files still do not match the expected content.

- [ ] **Step 3: Write the minimal unit files**

Run:

```bash
mkdir -p /home/xiaomu/service_control/deploy/systemd
```

`service-control-api.service` should include:

```ini
[Service]
WorkingDirectory=/home/xiaomu/service_control
Environment=PORT=10005
ExecStart=/home/xiaomu/service_control/venv/bin/python /home/xiaomu/service_control/scripts/run_api.py
Restart=always
```

and:

```ini
[Install]
WantedBy=default.target
```

`service-control-cloudflared.service` should include:

```ini
[Unit]
After=network-online.target service-control-api.service
Wants=network-online.target service-control-api.service
```

and:

```ini
[Service]
WorkingDirectory=/home/xiaomu/service_control
ExecStart=/usr/bin/cloudflared tunnel --no-autoupdate --protocol http2 run --token-file /home/xiaomu/.config/cloudflared/service-control.token
Restart=always
```

and:

```ini
[Install]
WantedBy=default.target
```

Document in `README.md`:

- how to create the virtualenv
- how to install dependencies
- how to write `/home/xiaomu/.config/cloudflared/service-control.token`
- how to symlink both user units into `~/.config/systemd/user/`
- how to enable and restart both user services
- how to verify local and public `/health`
- how to call `/status`, `/image-reader/turn-on`, `/image-reader/turn-off`, `/image-generator/turn-on`, `/image-generator/turn-off`

- [ ] **Step 4: Run the unit tests to verify they pass**

Run:

```bash
cd /home/xiaomu/service_control
python3 -m unittest tests.test_systemd_units -v
```

Expected: PASS

- [ ] **Step 5: Run the full test suite again**

Run:

```bash
cd /home/xiaomu/service_control
python3 -m unittest discover -s tests -v
```

Expected: PASS

### Task 6: Install the user services, add the tunnel token, and verify end-to-end behavior

**Files:**
- Create: `/home/xiaomu/.config/cloudflared/service-control.token`
- Create: `/home/xiaomu/.config/systemd/user/service-control-api.service`
- Create: `/home/xiaomu/.config/systemd/user/service-control-cloudflared.service`

- [ ] **Step 1: Create the runtime environment**

Run:

```bash
mkdir -p /home/xiaomu/service_control/scripts
mkdir -p /home/xiaomu/service_control/deploy/systemd
mkdir -p /home/xiaomu/service_control/tests
python3 -m venv /home/xiaomu/service_control/venv
/home/xiaomu/service_control/venv/bin/pip install -r /home/xiaomu/service_control/requirements.txt
mkdir -p /home/xiaomu/.config/cloudflared
chmod 700 /home/xiaomu/.config/cloudflared
```

Expected: the virtualenv exists and dependencies install without errors.

- [ ] **Step 2: Write the Cloudflare tunnel token file**

Manual secret input required. Use the real tunnel token supplied by the operator for `service-control.kukukala.com`, but do not write that token into the repository or the plan document.

Run:

```bash
read -r -s SERVICE_CONTROL_TUNNEL_TOKEN
printf '\n'
printf '%s\n' "$SERVICE_CONTROL_TUNNEL_TOKEN" > /home/xiaomu/.config/cloudflared/service-control.token
chmod 600 /home/xiaomu/.config/cloudflared/service-control.token
unset SERVICE_CONTROL_TUNNEL_TOKEN
```

Expected: the token file exists with owner-only permissions.

- [ ] **Step 3: Confirm the tunnel host is configured for the control port**

This is an external prerequisite, not something the local control-service code can create. Verify in the Cloudflare Zero Trust dashboard for the tunnel represented by `/home/xiaomu/.config/cloudflared/service-control.token` that there is a public hostname entry for:

```text
service-control.kukukala.com -> http://127.0.0.1:10005
```

If the hostname route is missing, create or correct it in the dashboard before continuing.

Expected: the Cloudflare side already routes `service-control.kukukala.com` to the local control-service port before public health checks begin.

- [ ] **Step 4: Install the user-level unit symlinks**

Run:

```bash
mkdir -p /home/xiaomu/.config/systemd/user
ln -sfn /home/xiaomu/service_control/deploy/systemd/service-control-api.service /home/xiaomu/.config/systemd/user/service-control-api.service
ln -sfn /home/xiaomu/service_control/deploy/systemd/service-control-cloudflared.service /home/xiaomu/.config/systemd/user/service-control-cloudflared.service
```

- [ ] **Step 5: Reload, enable, and start the user services**

Run:

```bash
systemctl --user daemon-reload
systemctl --user enable service-control-api.service service-control-cloudflared.service
systemctl --user restart service-control-api.service service-control-cloudflared.service
```

Expected: both services become `enabled` and `active`.

- [ ] **Step 6: Verify local control-service health**

Run:

```bash
curl http://127.0.0.1:10005/health
curl http://127.0.0.1:10005/status
```

Expected:

```json
{"status":"ok"}
```

and a JSON object containing both controlled services.

- [ ] **Step 7: Verify public health and status**

Run:

```bash
curl https://service-control.kukukala.com/health
curl https://service-control.kukukala.com/status
```

Expected: the same successful JSON responses as the local endpoints.

- [ ] **Step 8: Verify remote control of `image-read-api.service`**

Run:

```bash
curl https://service-control.kukukala.com/image-reader/turn-on
systemctl --user is-active image-read-api.service
curl https://service-control.kukukala.com/image-reader/turn-off
systemctl --user is-active image-read-api.service
```

Expected:

- first control call returns `200` with `desired_state=active`
- `systemctl --user is-active image-read-api.service` prints `active`
- second control call returns `200` with `desired_state=inactive`
- `systemctl --user is-active image-read-api.service` prints `inactive`

- [ ] **Step 9: Verify remote control of `image-generate-api.service`**

Run:

```bash
curl https://service-control.kukukala.com/image-generator/turn-off
systemctl --user is-active image-generate-api.service
curl https://service-control.kukukala.com/image-generator/turn-on
systemctl --user is-active image-generate-api.service
```

Expected:

- first control call returns `200` with `desired_state=inactive`
- `systemctl --user is-active image-generate-api.service` prints `inactive`
- second control call returns `200` with `desired_state=active`
- `systemctl --user is-active image-generate-api.service` prints `active`

- [ ] **Step 10: Capture operational checks for future debugging**

Run:

```bash
systemctl --user status service-control-api.service --no-pager
systemctl --user status service-control-cloudflared.service --no-pager
journalctl --user -u service-control-api.service -n 100 --no-pager
journalctl --user -u service-control-cloudflared.service -n 100 --no-pager
```

Expected: both services show healthy runtime state and recent logs without crash loops.
