# Service Control Design

## Goal

在 `/home/xiaomu/service_control` 新增一个独立控制服务，通过 `https://service-control.kukukala.com` 远程启停以下 user-level systemd API 服务：

- `image-read-api.service`
- `image-generate-api.service`

控制入口必须在目标 API 停止后仍然可访问，因此控制服务和对应 Cloudflare Tunnel 必须作为独立常驻进程运行，不得复用被控制 API 自身的 HTTP 入口。

## User-Approved Constraints

- 控制服务代码放在 `/home/xiaomu/service_control`
- 只控制 `*-api.service`，不控制任何 `*-cloudflared.service`
- 控制服务和 tunnel 都使用 `xiaomu` 的 user-level systemd
- 机器已满足 `loginctl show-user xiaomu` 中 `Linger=yes`
- 外网入口固定为 `https://service-control.kukukala.com`
- 本地监听固定为 `127.0.0.1:10005`
- 不增加鉴权
- 公开路径固定为：
  - `/health`
  - `/status`
  - `/image-reader/turn-on`
  - `/image-reader/turn-off`
  - `/image-generator/turn-on`
  - `/image-generator/turn-off`

## Non-Goals

- 不做网页控制台
- 不做通用 systemd 控制器，不接受任意 service 名称
- 不控制 `image-read-cloudflared.service` 或 `image-generate-cloudflared.service`
- 不在本次设计里加入鉴权、审计、限流或多租户能力
- 不修改 `image_read` 和 `image_generate` 现有业务接口

## Architecture

### Components

控制服务目录结构保持最小化：

- `api.py`
  - FastAPI 应用入口
  - 定义固定 GET 路由
  - 负责把 HTTP 请求映射到白名单控制动作
- `service_manager.py`
  - 唯一允许执行 systemd 控制命令的模块
  - 持有公开路径和 systemd unit 的固定映射
  - 封装 `start`、`stop`、`status` 查询
- `scripts/run_api.py`
  - 启动入口，监听 `127.0.0.1:10005`
- `deploy/systemd/service-control-api.service`
  - user-level API unit
- `deploy/systemd/service-control-cloudflared.service`
  - user-level tunnel unit
- `tests/test_api.py`
  - HTTP 路由和 JSON 返回测试
- `tests/test_service_manager.py`
  - 白名单映射和 systemd 调用测试
- `tests/test_systemd_units.py`
  - unit 文件关键字段测试
- `README.md`
  - 部署、启停、验证说明

### Runtime Layout

请求链路固定为：

1. 外部请求进入 `https://service-control.kukukala.com`
2. `service-control-cloudflared.service` 将请求转发到 `http://127.0.0.1:10005`
3. `service-control-api.service` 处理请求
4. `service_manager.py` 根据固定路由选择目标 unit
5. 控制服务调用 `systemctl --user start/stop <unit>`
6. 控制服务再查询目标 unit 当前状态并返回 JSON

该设计保证：

- `image-read-api.service` 被关闭后，`/image-reader/turn-on` 仍然可访问
- `image-generate-api.service` 被关闭后，`/image-generator/turn-on` 仍然可访问
- 控制面与业务面解耦，不共享监听端口或服务进程

## Route Design

所有接口都返回 JSON，不返回 HTML，不做页面跳转。

### `GET /health`

返回控制服务自身可用性：

```json
{"status":"ok"}
```

### `GET /status`

返回两个受控服务的当前状态。返回结构固定为：

```json
{
  "services": {
    "image-reader": {
      "service": "image-read-api.service",
      "active_state": "active"
    },
    "image-generator": {
      "service": "image-generate-api.service",
      "active_state": "inactive"
    }
  }
}
```

`active_state` 直接返回 `systemctl --user is-active` 的归一化结果。当前设计允许的状态值为：

- `active`
- `inactive`
- `failed`
- `activating`
- `deactivating`
- `unknown`

### `GET /image-reader/turn-on`

固定执行：

```bash
systemctl --user start image-read-api.service
```

执行后查询最终状态并返回：

```json
{
  "ok": true,
  "service_key": "image-reader",
  "service": "image-read-api.service",
  "action": "turn-on",
  "desired_state": "active",
  "active_state": "active",
  "message": "service started"
}
```

### `GET /image-reader/turn-off`

固定执行：

```bash
systemctl --user stop image-read-api.service
```

成功返回结构固定为：

```json
{
  "ok": true,
  "service_key": "image-reader",
  "service": "image-read-api.service",
  "action": "turn-off",
  "desired_state": "inactive",
  "active_state": "inactive",
  "message": "service stopped"
}
```

### `GET /image-generator/turn-on`

固定执行：

```bash
systemctl --user start image-generate-api.service
```

成功返回结构固定为：

```json
{
  "ok": true,
  "service_key": "image-generator",
  "service": "image-generate-api.service",
  "action": "turn-on",
  "desired_state": "active",
  "active_state": "active",
  "message": "service started"
}
```

### `GET /image-generator/turn-off`

固定执行：

```bash
systemctl --user stop image-generate-api.service
```

成功返回结构固定为：

```json
{
  "ok": true,
  "service_key": "image-generator",
  "service": "image-generate-api.service",
  "action": "turn-off",
  "desired_state": "inactive",
  "active_state": "inactive",
  "message": "service stopped"
}
```

四个控制接口都复用统一 JSON 合同，必填字段固定为：

- `ok`
- `service_key`
- `service`
- `action`
- `desired_state`
- `active_state`
- `message`

`desired_state` 只允许：

- `active`
- `inactive`

`active_state` 使用与 `/status` 相同的状态值集合。

### HTTP Status Codes

状态码策略固定为：

- `/health`
  - 控制服务自身正常时返回 `200`
- `/status`
  - 成功返回状态快照时返回 `200`
- 四个控制接口
  - 目标 unit 达到期望状态时返回 `200`
  - `start` 命中已运行服务、`stop` 命中已停止服务，只要最终状态符合期望，也返回 `200`
  - `systemctl` 执行失败时返回 `503`
  - `systemctl` 执行后目标 unit 未达到期望状态时返回 `503`
  - 目标 unit 进入 `failed` 时返回 `503`

## Service Boundary Rules

`service_manager.py` 必须是唯一的 systemd 调用入口，并严格执行以下边界：

- 只允许两个公开 service key：
  - `image-reader`
  - `image-generator`
- 只允许两类动作：
  - `turn-on`
  - `turn-off`
- `service key -> unit name` 映射必须写死在代码里
- 不允许从 query 参数、body、header 中接收任意 unit 名
- 不允许控制 `service-control-api.service` 自身
- 不允许控制任何 cloudflared unit

这个边界是“无鉴权”前提下的最小风险控制。公网虽然可直接访问，但只能触发 4 个固定动作。

## systemd Design

### `service-control-api.service`

设计要求：

- user-level unit
- `WorkingDirectory=/home/xiaomu/service_control`
- 通过控制服务自己的虚拟环境启动
- 监听 `127.0.0.1:10005`
- `Restart=always`
- `WantedBy=default.target`

### `service-control-cloudflared.service`

设计要求：

- user-level unit
- 依赖 `network-online.target` 和 `service-control-api.service`
- 把公网域名转发到 `127.0.0.1:10005`
- `Restart=always`
- `WantedBy=default.target`

为了避免把 tunnel token 暴露在进程参数中，token 应保存在独立文件里，例如：

```text
/home/xiaomu/.config/cloudflared/service-control.token
```

user-level cloudflared unit 使用 `--token-file` 引用该文件，而不是把 token 明文拼进 `ExecStart` 参数。

## Error Handling

### systemd Command Failure

如果 `systemctl --user start/stop ...` 返回非 0：

- HTTP 返回 `503`
- `ok=false`
- `message` 包含精简后的失败原因
- 再次查询并附带当前 `active_state`

失败时控制接口仍使用统一 JSON 合同，例如：

```json
{
  "ok": false,
  "service_key": "image-reader",
  "service": "image-read-api.service",
  "action": "turn-on",
  "desired_state": "active",
  "active_state": "failed",
  "message": "systemctl start failed"
}
```

### Already Active / Already Inactive

`start` 作用于已运行服务、`stop` 作用于已停止服务，不视为错误。接口直接返回目标当前状态即可。

### Failed State

如果目标 unit 进入 `failed`：

- 返回 `503`
- 返回 `ok=false`
- `active_state="failed"`
- `message` 明确提示服务未成功达到期望状态

### Control Service Isolation

控制服务只负责下发命令和读取状态，不等待业务服务健康检查，也不代理业务 `/health`。例如：

- `turn-on` 只确认 systemd 状态是否进入 `active`
- 不额外轮询 `http://127.0.0.1:18000/health`
- 不额外轮询 `http://127.0.0.1:19000/health`

这样能保持接口简单、快速、边界明确。

## Testing Strategy

### Unit Tests

`tests/test_service_manager.py` 覆盖：

- service key 到 unit 名的固定映射
- `turn-on` 和 `turn-off` 对应的 `systemctl --user` 调用
- 状态查询逻辑
- 非法 service key 或非法动作不会进入 systemd 调用路径

这些测试通过 mock `subprocess.run` 完成，不直接操作真实 systemd。

### API Tests

`tests/test_api.py` 覆盖：

- `/health`
- `/status`
- 四个控制路由
- 返回 JSON 结构完整
- 未定义路径返回 `404`

API 测试通过注入 fake service manager 完成，不直接启停真实服务。

### Deployment Tests

`tests/test_systemd_units.py` 覆盖：

- API unit 的 `ExecStart`、监听端口、`Restart=always`
- cloudflared unit 对 API unit 的依赖
- cloudflared unit 使用 `--token-file`
- 两个 unit 都是 `WantedBy=default.target`

## Operational Notes

- `image-read-api.service` 当前已经迁移到 user-level systemd，可直接被控制服务操作
- `image-generate-api.service` 当前也已经运行在 user-level systemd，可直接被控制服务操作
- 控制服务上线后，业务服务停止不会影响控制入口
- 由于用户明确选择不加鉴权，该公网控制面应视为“知道 URL 即可操作”的受信入口

## Implementation Notes For Planning

- 新工作目录是 `/home/xiaomu/service_control`，不复用当前 `image_read` 仓库目录
- 需要新增完整 README 和部署说明
- 需要新增 user-level unit 安装说明
- 需要验证：
  - `http://127.0.0.1:10005/health`
  - `https://service-control.kukukala.com/health`
  - 四个控制路由至少能对目标 unit 产生预期状态变化
