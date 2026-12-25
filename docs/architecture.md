# 局域网音乐同步（V1.0.1 MVP）— 架构与当前状态

> 状态（v1.8.3）：**阶段 1 + 手动增量文件同步已完成**（设备身份、mDNS 发现、TLS 连接、配对、单连接、心跳、5 分钟业务空闲断开、平台组合限制、HTTP API、SQLite 存储）。
> 角色划分：**Android ↔ Android 完整对等同步**（互连后任一方点「同步」把本机音乐单向发送给对端）；**PC 仅作为工具端**，只发现 / 配对 / 主动连接 Android 设备，点「同步」把已连接手机的音乐**增量拉取到 PC 本地**（按 SHA-256 去重，同路径不同内容保留 `xxx (from-设备名).ext` 副本，不覆盖不删除）；手机端扫描不显示 PC、不主动连接/断开 PC（即使已配对），PC 连入时手机端不显示同步面板。不做自动同步或双向合并，不含 SAF 扫描与前台服务通知。

## 1. 技术选型（按用户约束调整）

| 规格书建议 | 实际实现 |
|---|---|
| Rust 跨平台核心 | **不用 Rust**：Android 用 Java（平台 API），Windows 桌面用现有 Python（PySide6） |
| Tauri 桌面 / Android | 复用现有两端工程：`windows/player`（PySide6）、`android`（原生 Java，`build.mjs` 直出 APK） |
| 第三方库 / DLL | **桌面端单文件零第三方依赖**：`windows/player/app/lan_sync.py` 仅用 Python 标准库（`ssl`/`socket`/`sqlite3`/`hashlib`…），自签 RSA 证书用纯 Python 生成，无需 pip 安装或额外 DLL |
| SQLite | 两端各用内置 SQLite（桌面 `sqlite3`，Android `SQLiteDatabase`），表结构一致 |
| mDNS / DNS-SD | 桌面端纯 Python DNS-SD 响应器 + 浏览器（`_music-sync._tcp.local`，UDP 5353）；Android 用系统 `NsdManager` |
| HTTP / WebSocket | 两端各自实现最小 HTTP/1.1 + RFC 6455 WebSocket；HTTP 与 WebSocket 共用 TCP 18080 |
| TLS | 自签 RSA-2048 X.509 证书（SHA-256 指纹固定），应用层挑战签名证明私钥持有 |

原功能保持不变：现有导入 / 播放 / 歌单 / 歌词 / 主题等代码未改动，仅在两端各增加同步模块与入口（Android 设置菜单新增一项、桌面顶栏新增同步图标按钮）。

## 2. 平台组合矩阵（强制）

| 发起端 \ 对端 | Android | Windows |
|---|---:|---:|
| **Windows** | ✅ 支持 | ❌ 拒绝 `UNSUPPORTED_PEER_PLATFORM` |
| **Android** | ✅ 支持 | ✅ 支持 |

- Windows 端发现列表只展示 Android 设备（`SyncNode.discovered_devices(visible_only=True)` 过滤）。
- Android 端展示 Windows 与 Android 设备。
- 校验发生在协议层（`device_info` 交换后，TLS + 身份验证之后，按已认证 device_info 里的 `platform` 判断），**不仅隐藏 UI**：手动 IP 连接、两端主动/被动都会拒绝 Windows ↔ Windows，并给出错误码与提示。
- 桌面端 `SyncNode` / Android `LanSync` 均允许注入 `platform`，便于自动化测试覆盖矩阵。

## 3. 模块划分

### 3.1 Windows 桌面端（单文件 `windows/player/app/lan_sync.py`）

| 段落 | 职责 |
|---|---|
| 常量 / 错误码 / `pair_supported` | 协议版本、超时、错误码与平台矩阵 |
| 密码学（`_rsa_generate` / DER / X.509 / `Identity` / `load_or_create_identity`） | 生成/持久化 RSA-2048 私钥与自签证书、指纹、签名与验签；启动时若身份文件损坏则重建为新设备 |
| `SyncStore` | SQLite 读写（kv / devices / 预留业务表） |
| `MdnsService` + DNS 编解码 | 纯 Python mDNS 响应器与浏览器；按接口分别广播/应答 A 记录（多网卡主机只通告对端可达网段的 IP） |
| `WSStream` / HTTP 解析 | WebSocket 帧编解码（支持掩码/控制帧/大小帧）、HTTP 头解析、升级握手 |
| `PeerConnection` | 单连接状态机：TLS → WS → device_info → 身份挑战 → 平台检查 → 配对/已配对重连 → 心跳线程 + 空闲线程 → 关闭；请求/响应关联与超时 |
| `SyncNode` | 生命周期（`start/stop`）、255 字节以内的 TCP 监听与自增端口回退、HTTP API、入站连接处理、出站 `connect`、探索开关、发现/已配对列表快照、事件回调 `SyncListener` |
| Qt 界面 | `QtSyncBridge`（工作线程事件/配对弹窗调度到主线程）、`SyncDialog`（本机信息、探索开关、发现/已配对列表、手动 IP 连接、状态行）、`PairConfirmDialog`（对端信息 + 6 位确认码 + 身份变化警告） |

线程模型：监听线程、每连接握手线程 + 读线程 + 心跳线程 + 空闲线程、mDNS 线程、出站拨号线程；节点与连接内部用锁/Event 保护；Qt 只通过信号槽与定时刷新（400ms）与核心交互。

### 3.2 Android 端（`LanSync.java` 核心 + `SyncActivity.java` 界面 + `activity_sync.xml`）

| 成员 | 职责 |
|---|---|
| `Identity` / DER / X.509 | `KeyPairGenerator` RSA-2048 + `Signature(SHA256withRSA)` 手工构造 X.509 v3 自签证书；私钥 PKCS#8 与证书 DER 存 SQLite `kv` |
| SQLite | `openOrCreateDatabase("sync.db")`，表结构同桌面端 |
| `SSLContext` / `SSLServerSocket` / `SSLSocket` | 服务端与客户端 TLS；客户端取对端证书指纹与 `device_info.cert` 比对；服务端用挑战签名验证对端私钥 |
| `NsdManager` | `registerService`（TXT：uuid/name/platform/version/protocol/port）+ `discoverServices` + 串行 `resolveService` 队列 |
| `PeerConnection`（内部类） | 与 Python 对等的连接状态机；WebSocket 客户端帧加掩码、服务端帧不加掩码；心跳 30s、空闲 300s；请求挂起表 `Pending` |
| `PairPrompt` / `Listener` | 配对确认弹窗请求（挂起等待用户点击接受/拒绝，超时 90s）；状态/通知回调统一 post 到主线程 |
| `SyncActivity` | 本机设备卡片、探索开关（Switch）、发现设备列表、已配对设备列表（连接/断开/解除配对）、手动 IP + 端口连接、状态行；配对确认 `AlertDialog`（大号等宽确认码 + 身份变化警告） |

生命周期：`LanSync` 为进程级单例，首次打开同步页时 `start()` 启动 TCP 服务与 NSD；关闭同步页只解绑 UI 监听，服务与已有连接保留（与规格"探索窗口关闭只关闭 UI"一致）。进程被系统回收后重建视为新启动（前台服务/通知已放弃）。

## 4. 身份、配对与安全边界

- 设备身份 = 持久化 UUID（mDNS 仅用于展示/发现，不承担身份判断）+ 随机 6 位数字显示名（允许重复）。
- 首次连接必须先交换 `device_info` 并通过挑战签名验证私钥持有；已配对设备还要求证书指纹与本地记录一致，否则进入"身份变化"重新确认流程（`changed=True` 警告）。
- 确认码由 `nonce` 与两端证书指纹确定性派生（6 位数字），两端各自展示、各自用户确认；任一方拒绝/取消都会终止且不写入配对。
- 未配对设备只能访问公开的 `/api/device/info`；`/api/manifest` 等扩展业务接口返回 `401 UNAUTHORIZED`（配对凭据/客户端证书鉴权扩展已放弃）。
- 文件系统访问：Android 仅读写应用私有 `files/music`，SAF 授权与外部目录扫描已放弃。

## 5. 连接状态与计时

- 连接状态：`DISCONNECTED → CONNECTING → AUTHENTICATING → CONNECTED → CLOSING → DISCONNECTED`。
- 心跳：连接建立后每 30s 发送 `ping`，收到 `pong` 计为存活；连续 2 次心跳请求超时/失败 → 以 `HEARTBEAT_TIMEOUT` 关闭。
- 业务空闲：`last_business` 只在 `device_info`、`verify_identity`、配对、`sync_request`、`touch_activity()`（阶段 2 传输活动）等业务消息时更新；**`ping/pong` 不更新**；空闲达到 300s 且无活动同步任务 → 以 `IDLE_TIMEOUT` 关闭。两端实现一致，且可注入短超时用于测试。
- 探索开关关闭：停止广播与扫描、拒绝新连接（现有连接保留，业务可继续）；重新打开后恢复发现与接收入站连接。

## 6. 存储与后续阶段

数据位置：
- 桌面：`%LOCALAPPDATA%\MusicPlayerDesktop\sync.db`、`sync\identity.json`（证书/私钥）；`MUSICPLAYER_DATA_DIR` 可覆盖。
- Android：应用私有数据库 `sync.db`（`/data/data/com.musicplayer/databases/`）。

已实现：点击「同步」单向 Manifest 交换 + 增量去重（SHA-256）+ 冲突命名 + 流式传输 + `.part` + SHA-256 校验 + 原子提交 + 单连接限制；PC 端使用 `GET /api/sync/file` 从手机拉取，全程 PC 出站连接，无需放行 PC 入站端口。
阶段 2–3 / 阶段 3 扩展项（逻辑同步库与 `library_id` 映射、扫描与哈希缓存、Manifest 分页交换、双向合并计划、取消/异常恢复、Android SAF 适配与前台服务通知、Android ↔ Android 双机真机互测等）**已放弃，不实现、不测试**。
