# 同步协议（阶段 1 + 手动增量同步实现）

协议版本 `protocol_version = 1`；应用版本 `1.0.1`（Android 1.8.3 / versionCode 14）。桌面端实现见 `windows/player/app/lan_sync.py`，Android 实现见 `android/app/src/main/java/com/musicplayer/LanSync.java`，两端逐字段对齐。

## 1. 传输层

- 单一 TCP 监听端口：默认 `18080`（被占用时依次尝试 18081–18084；mDNS TXT `port` 与 SRV 携带实际端口）。
- 连接建立后立即 TLS 握手（两端都是自签 RSA-2048 证书；客户端不校验证书链，改为固定对端证书 SHA-256 指纹；服务端通过应用层挑战签名认证对端）。
- HTTP/1.1 与 WebSocket 共用该端口：
  - `GET /ws` + `Upgrade: websocket`（RFC 6455，`Sec-WebSocket-Version: 13`）→ 控制通道。
  - 其他 `/api/*` → 短连接 HTTP JSON（`Connection: close`）。

## 2. WebSocket 信封

```json
{
  "protocol_version": 1,
  "type": "device_info",
  "request_id": "uuid",
  "timestamp": 1790000000,
  "data": {}
}
```

- 请求方生成 `request_id`；响应沿用同一个 `request_id`。双方同时发起的同类型请求用各自不同的 `request_id` 区分。
- 收到 `protocol_version != 1`：回复 `error{code:"PROTOCOL_VERSION_UNSUPPORTED"}` 并以该错误码关闭连接。
- 未知消息类型：回复 `error{code:"UNKNOWN_MESSAGE"}`（连接保持）。
- 非法 JSON / 缺字段：`error{code:"INVALID_MESSAGE"}`。
- 仅文本帧（opcode 1）；支持 7/16/64 位长度；客户端→服务端必须掩码；`ping`/`pong`/`close` 控制帧由 WebSocket 层处理（与业务 `ping`/`pong` 消息无关）。
- 单帧上限 8 MB（阶段 2 文件内容不走 WebSocket，走 HTTP 流式接口）。

## 3. 消息类型

| type | 方向 | data | 说明 |
|---|---|---|---|
| `device_info` | 双向请求/响应 | `{uuid,name,platform,version,protocol,port,cert}`（`cert` 为证书 DER 的 Base64） | 连接后双方各自立即请求对方；响应携带自己的 `device_info`。接收方校验 `sha256(cert) == TLS 对端证书指纹`（客户端侧）并解析证书公钥 |
| `verify_identity` | 双向请求/响应 | 请求 `{nonce}`；响应 `{signature}`（私钥对 nonce ASCII 字节做 RSASSA-PKCS1-v1_5 SHA-256 的 Base64） | 证明对端持有 `device_info.cert` 对应私钥（服务端无客户端证书，因此必须做此步）；校验失败 → `IDENTITY_MISMATCH`；属握手消息，不重置业务空闲计时 |
| `pair_request` | 发起方 → 接收方 | `{nonce, confirm_code, device: device_info}` | 发起方用户确认后发送；接收方重算确认码并弹窗等用户确认 |
| `pair_accept` | 接收方 → 发起方（响应） | `{nonce, confirm_code}` | 接收方接受并已保存配对；发起方校验后保存配对 |
| `pair_reject` | 任意方向 | `{code, message}` | 拒绝配对（响应或主动推送，例如发起方在本地取消时） |
| `ping` | 双向请求 | `{seq}` | 心跳（默认 30s）；**不重置业务空闲计时** |
| `pong` | 响应 | `{echo}` | 对应 `ping` 的响应 |
| `sync_request` | 任一方点击「同步」发起 | `{session_id, manifest:[{path,size,sha256}]}` | 接收方回复 `sync_accept`（含自己的 manifest / `session_id` / `token`）或 `sync_reject`（`BUSY` 等）。**Android ↔ Android：发起方 PUT 推送本机文件；PC → Android：PC 作为发起方 GET 拉取手机文件，手机仅作文件服务端且不显示同步面板** |
| `sync_accept` | 响应 | `{session_id, token, manifest}` | 接受手动同步，发放会话令牌并交换接收方 Manifest |
| `sync_reject` | 响应 | `{code, message}` | 拒绝同步（如 `BUSY`、`NOT_IMPLEMENTED` 保留码） |
| `sync_progress` | 发起方 → 接收方 | `{session_id, phase, done, total, current, sent, text}` | 传输进度 |
| `sync_complete` | 发起方 → 接收方 | `{session_id, sent, skipped, failed, errors, message}` | 同步完成汇总 |
| `sync_cancel` | 任意方向 | `{session_id, reason}` | 取消 / 中断同步 |
| `error` | 双向 | `{code, message}` | 错误响应；未匹配挂起请求的 `error` 会以该 code 关闭连接 |

## 4. 错误码

| 错误码 | 含义 |
|---|---|
| `UNSUPPORTED_PEER_PLATFORM` | 平台组合不支持（Windows ↔ Windows 或未知平台） |
| `PROTOCOL_VERSION_UNSUPPORTED` | 协议版本不兼容 |
| `IDENTITY_MISMATCH` | 证书指纹不符 / 挑战签名校验失败 / 无法解析证书 |
| `UNAUTHORIZED` | HTTP API 未配对 |
| `USER_REJECTED` | 用户拒绝或取消配对 / 对方拒绝 |
| `PAIR_CODE_MISMATCH` | 配对确认码不一致 |
| `TIMEOUT` | 请求等待响应超时 |
| `HEARTBEAT_TIMEOUT` | 心跳连续失败 |
| `IDLE_TIMEOUT` | 业务空闲达到 300 秒 |
| `UNKNOWN_MESSAGE` / `INVALID_MESSAGE` | 未知类型 / 报文非法 |
| `NOT_IMPLEMENTED` | 阶段 1 未实现的文件同步接口 |
| `CONNECTION_FAILED` | 出站连接失败（不可达 / 被拒绝 / 被防火墙拦截） |
| `USER_DISCONNECTED` / `CONNECTION_CLOSED` | 本地断开 / 对端关闭 |
| `INTERNAL_ERROR` | 内部错误 |

## 5. 连接建立顺序

```text
客户端（发起方）                              服务端（接收方）
── TCP + TLS 握手 ───────────────────────▶
── WS GET /ws 升级 ───────────────────────▶
── device_info 请求 ─────────────────────▶
◀──────────────────── device_info 响应 ────
◀──────────────────── device_info 请求 ────
── device_info 响应 ─────────────────────▶
── verify_identity(nonce) 请求 ───────────▶
◀────────────── verify_identity 响应 ─────
── verify_identity(nonce) 请求 ◀───────────
────────────── verify_identity 响应 ──────▶
   校验平台组合（不通过：发送 error 并关闭）
   已配对且指纹一致 → CONNECTED（更新 last_seen）
   否则：发起方计算确认码 → 用户确认 → pair_request
        接收方校验确认码 → 用户确认 → pair_accept（双方写库）→ CONNECTED
```

## 6. 配对确认码

```text
a, b = sorted([fp_initiator, fp_responder])       # 64 位小写 hex 证书 SHA-256
digest = SHA-256("music-sync-pair|v1|" + nonce + "|" + a + "|" + b)
code = "%06d" % (int.from_bytes(digest[0:4], "big") % 1000000)
```

`nonce` 为发起方生成的 16 位十六进制随机串，随 `pair_request` 发送；接收方独立重算并比对。两端 Python / Java 实现一致（真机配对确认码 583265 两端一致）。

## 7. HTTP API（阶段 1）

| 方法 | 路径 | 阶段 1 行为 |
|---|---|---|
| GET | `/api/device/info` | `200` + `{"protocol_version":1,"device":{...}}`（公开信息） |
| GET / PUT | `/api/sync/file?session=&token=&path=&sha256=&size=` | 仅在 `sync_accept` 后凭会话令牌开放；`GET` 带 `session/token/path`，`PUT` 另带 `sha256/size`；校验失败 `401/400/409/422`，成功 `200`，响应均为 JSON（`Connection: close`） |
| GET | `/api/manifest` | `401 UNAUTHORIZED`（Manifest 改由 `sync_request / sync_accept` 交换） |
| POST | `/api/sync/session` `/api/sync/plan` `/api/sync/cancel` | `501 NOT_IMPLEMENTED`（预留） |

所有未知路径返回 `401`（未配对）或 `404`；除文件流响应外均为 JSON、`Connection: close`。文件传输另开 TLS socket 连接对端 `device_info.port`，因此对端必须允许该端口入站。

## 8. mDNS / DNS-SD

- 服务类型：`_music-sync._tcp.local`；实例名：`<6 位设备名>._music-sync._tcp.local`；主机名：`music-sync-<设备名>.local`。
- TXT（标准 key=value 字符串）：`uuid`、`name`、`platform`（`windows|android`）、`version=1.0.1`、`protocol=1`、`port`。不含密钥/令牌/目录信息。
- 记录：PTR（`_music-sync._tcp.local → 实例`）、SRV（实例 → 主机 + 端口）、TXT、A（主机 → IPv4）。
- 桌面响应器：启动与每 20s 按接口逐一组播公告；收到查询时按来源地址选择对应接口的本地 IP 作为 A 记录（多网卡主机避免通告对端不可达的网段）；来源端口非 5353 时单播应答，否则组播 + 单播双发（兼容热点/AP 隔离）。浏览器每 2s 查询 PTR，解析 PTR/SRV/TXT/A 与压缩指针；15s 未见更新则标记离线。
- Android：`NsdManager.registerService` / `discoverServices` / `resolveService`（串行队列避免并发解析失败）；`onServiceLost` 移除对应发现项。
- 发现信息仅用于 UI 与连接地址，身份以 `device_info` + 证书指纹为准。

## 9. 超时与关闭

- 请求超时（`device_info`/`verify_identity`/`ping`）：默认 8s（`ping` 取 `min(10s, 心跳间隔)`）。
- 配对确认等待：发起/接收双方均最长 90s（超时按拒绝处理）。
- 心跳：30s 周期，连续 2 次失败 → `HEARTBEAT_TIMEOUT`。
- 业务空闲：300s → `IDLE_TIMEOUT`；有活动同步任务（`sync_active`）时不触发；`ping/pong` 不续期。
- 关闭连接：发送 WS close 帧 → 关闭 socket → 唤醒所有挂起请求（以关闭错误码失败）→ 状态置 `DISCONNECTED` → 通知 UI；非主动/非对端关闭的错误码会显示到状态行与 Toast。
