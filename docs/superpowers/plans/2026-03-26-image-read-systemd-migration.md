# Image Read Systemd Migration Implementation Plan

> **For agentic workers:** REQUIRED: Use superpowers:subagent-driven-development (if subagents available) or superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Migrate `image_read` from Docker Compose runtime to user-level systemd services that auto-start at boot, while preserving local `18000` health checks and the public Cloudflare tunnel.

**Architecture:** Version the user service units in the repo under `deploy/systemd/`, then install symlinks into `~/.config/systemd/user/` so systemd uses tracked files. Run the API directly from the local virtualenv on port `18000`, run cloudflared as a separate dependent user service, remove Docker deployment files, and update docs to describe the systemd-based workflow.

**Tech Stack:** Python, unittest, systemd user services, cloudflared

---

## Chunk 1: Service Templates And Migration

### Task 1: Add failing tests for systemd unit templates

**Files:**
- Create: `tests/test_systemd_units.py`
- Create: `deploy/systemd/image-read-api.service`
- Create: `deploy/systemd/image-read-cloudflared.service`

- [ ] **Step 1: Write the failing tests**

```python
def test_image_read_api_unit_targets_local_port_18000():
    ...

def test_image_read_cloudflared_unit_depends_on_api():
    ...
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `PYTHONPATH=/home/xiaomu venv/bin/python -m unittest tests.test_systemd_units`
Expected: FAIL because the unit files do not exist yet.

- [ ] **Step 3: Write minimal implementation**

```ini
[Service]
ExecStart=/home/xiaomu/image_read/venv/bin/python /home/xiaomu/image_read/scripts/run_api.py
Environment=PORT=18000
```

```ini
[Unit]
After=network-online.target image-read-api.service
Wants=network-online.target image-read-api.service
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `PYTHONPATH=/home/xiaomu venv/bin/python -m unittest tests.test_systemd_units`
Expected: PASS

### Task 2: Install and enable user services

**Files:**
- Modify: `/home/xiaomu/.config/systemd/user/image-read-api.service`
- Modify: `/home/xiaomu/.config/systemd/user/image-read-cloudflared.service`

- [ ] **Step 1: Install symlinks from tracked unit files**

Run:

```bash
mkdir -p /home/xiaomu/.config/systemd/user
ln -sfn /home/xiaomu/image_read/deploy/systemd/image-read-api.service /home/xiaomu/.config/systemd/user/image-read-api.service
ln -sfn /home/xiaomu/image_read/deploy/systemd/image-read-cloudflared.service /home/xiaomu/.config/systemd/user/image-read-cloudflared.service
```

- [ ] **Step 2: Reload and enable the services**

Run:

```bash
systemctl --user daemon-reload
systemctl --user enable image-read-api.service image-read-cloudflared.service
```

- [ ] **Step 3: Ensure linger remains enabled**

Run: `sudo loginctl enable-linger xiaomu`
Expected: user services can start without login.

### Task 3: Remove Docker deployment artifacts and verify runtime

**Files:**
- Delete: `Dockerfile`
- Delete: `docker-compose.yml`
- Modify: `README.md`
- Modify: `local.env.example`

- [ ] **Step 1: Remove old containers**

Run:

```bash
sudo docker rm -f image-read-api image-read-cloudflared
```

- [ ] **Step 2: Start systemd services and verify local health**

Run:

```bash
systemctl --user restart image-read-api.service image-read-cloudflared.service
curl http://127.0.0.1:18000/health
```

Expected: `{"status":"ok"}`

- [ ] **Step 3: Verify public health**

Run: `curl https://image-reader.kukukala.com/health`
Expected: `{"status":"ok"}`
