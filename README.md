# Service Image Reader

一个通用的异步图片解读服务。

服务只做三件事：

- 下载图片并把最长边压到 `640`
- 按调用方传入的 `prompt` 执行模型推理
- 把模型原始输出文本返回给调用方

服务本身不校验输出是不是 JSON，也不强制任何字段结构。调用方如果要求模型输出 JSON，需要自己在上层验证。

当前运行约定：

- 项目目录：`/home/xiaomu/service-image-reader`
- 本地 API：`http://127.0.0.1:55010`
- 公网地址：`https://service-image-reader.kukukala.com`
- user unit：`image-reader-api.service`
- user unit：`image-reader-cloudflare-tunnel.service`

## 运行机制

- 单 worker 串行处理队列
- 队列任务状态：`queued` / `processing` / `succeeded` / `failed`
- 成功结果保存在 `job.result_text`
- 失败信息保存在 `job.error`
- 模型空闲 `30` 秒后自动卸载 GPU
- 已完成任务在创建 `24` 小时后删除
- worker 每 `3` 小时执行一次已完成任务清理

## API

### `GET /status`

返回服务健康状态：

```json
{"status":"ok"}
```

### `POST /jobs`

创建任务：

```json
{
  "image_url": "https://example.com/image.jpg",
  "prompt": "请描述这张图片，并只输出 JSON。"
}
```

返回：

```json
{
  "job_id": "xxxxxxxx",
  "status": "queued"
}
```

### `GET /jobs/{job_id}`

查询任务：

```json
{
  "job": {
    "id": "xxxxxxxx",
    "status": "succeeded",
    "image_url": "https://example.com/image.jpg",
    "prompt": "请描述这张图片，并只输出 JSON。",
    "result_text": "{\"foo\":\"bar\"}",
    "error": null,
    "created_at": 1710000000.0,
    "updated_at": 1710000005.0
  }
}
```

### `GET /progress`

返回当前任务统计：

```json
{
  "progress": {
    "total_jobs": 10,
    "queued_jobs": 2,
    "processing_jobs": 1,
    "succeeded_jobs": 6,
    "failed_jobs": 1,
    "completed_jobs": 7
  }
}
```

### `GET /doc`

返回服务接口说明和调用示例。

## 本地运行

```bash
cd /home/xiaomu/service-image-reader
python3 -m venv venv
venv/bin/pip install --upgrade pip
venv/bin/pip install torch torchvision --index-url https://download.pytorch.org/whl/cu130
venv/bin/pip install -r requirements.txt
PYTHONPATH=/home/xiaomu venv/bin/python scripts/run_api.py
```

本地健康检查：

```bash
curl http://127.0.0.1:55010/status
```

## systemd user-level

安装 user units：

```bash
mkdir -p /home/xiaomu/.config/systemd/user
ln -sfn /home/xiaomu/service-image-reader/deploy/systemd/image-reader-api.service \
  /home/xiaomu/.config/systemd/user/image-reader-api.service
ln -sfn /home/xiaomu/service-image-reader/deploy/systemd/image-reader-cloudflare-tunnel.service \
  /home/xiaomu/.config/systemd/user/image-reader-cloudflare-tunnel.service
systemctl --user daemon-reload
systemctl --user enable image-reader-api.service image-reader-cloudflare-tunnel.service
```

启动：

```bash
systemctl --user start image-reader-api.service
systemctl --user start image-reader-cloudflare-tunnel.service
```

检查：

```bash
systemctl --user status image-reader-api.service --no-pager
systemctl --user status image-reader-cloudflare-tunnel.service --no-pager
journalctl --user -u image-reader-api.service -n 100 --no-pager
journalctl --user -u image-reader-cloudflare-tunnel.service -n 100 --no-pager
```

## 开机自动恢复

要让 user-level systemd 在用户未登录时也能自动启动，需要开启 linger：

```bash
sudo loginctl enable-linger xiaomu
loginctl show-user xiaomu | rg Linger
```

预期：

```text
Linger=yes
```

## Cloudflare Tunnel

本项目不使用 system-level `cloudflared service install`，而是：

- 将 `cloudflared` 安装到 `~/.local/bin/cloudflared`
- 用 `~/.local/bin/run-cloudflared-main-route.sh` 强制绑定主路由真实出口 IP
- wrapper 会先启动一个本地 DNS forwarder，并让该 forwarder 用真实出口 IP 查询 `1.1.1.1` / `8.8.8.8`
- 用 `image-reader-cloudflare-tunnel.service` 作为 user-level systemd 服务运行

这样即使本机开启了 clash.verge TUN 模式，`cloudflared` 也不会再把 edge 域名解析成 `198.18.x.x` 这类 fake-IP。

如果本机的 clash.verge / mihomo 开启了 `fake-ip`，还需要确保以下域名被加入 `fake-ip-filter`，否则 Cloudflare Tunnel 的 edge 域名仍可能被劫持为 `198.18.x.x`：

- `argotunnel.com`
- `*.argotunnel.com`
- `+.argotunnel.com`
- `region1.v2.argotunnel.com`
- `region2.v2.argotunnel.com`
- `cftunnel.com`
- `*.cftunnel.com`
- `+.cftunnel.com`
- `h2.cftunnel.com`
- `quic.cftunnel.com`

`local.env` 至少应包含：

```bash
CLOUDFLARE_TUNNEL_TOKEN=<token>
CLOUDFLARE_PUBLIC_HOSTNAME=service-image-reader.kukukala.com
```

## 测试

单元测试：

```bash
PYTHONPATH=/home/xiaomu venv/bin/python -m unittest discover -s tests -v
```

批量队列基准：

```bash
PYTHONPATH=/home/xiaomu venv/bin/python scripts/benchmark_job_queue.py
```

测试清单默认在：

- `/home/xiaomu/service-image-reader/data/queue_benchmark_cases.json`

结果输出到：

- `/home/xiaomu/service-image-reader/outputs/`
