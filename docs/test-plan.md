# 测试计划与当前结果（阶段 1）

## 1. 自动化回归（桌面端单文件核心 + Qt 界面）

```bash
cd windows/player
py -3 tools/run_sync_tests.py
```

覆盖（全部使用独立临时目录，mDNS 关闭走 127.0.0.1 TLS/WS，Qt 使用 offscreen）：

| 用例 | 检查点 | 结果 |
|---|---|---|
| `identity_and_crypto` (9) | 身份持久化、6 位名称、证书指纹、公钥提取、签名验签、篡改拒绝、自签证书 TLS 握手对端指纹一致、数据收发 | ✅ |
| `mdns_codec` (10) | PTR/SRV/TXT/A 编解码、压缩指针解析、每接口 A 记录、畸形短包不崩溃 | ✅ |
| `pair_connect_heartbeat_idle` (16) | Windows↔Android 首次配对（两端确认码一致、落库、指纹存储）、Windows 列表隐藏 Windows、未知消息 → `UNKNOWN_MESSAGE`（`sync_request` 后由手动同步实现取代）、心跳不续期且 300s 业务空闲（测试用 2.2s）按时以 `IDLE_TIMEOUT` 断开、已配对重连不弹窗、业务活动（`touch_activity`）续期、主动断开 | ✅ |
| `platform_matrix` (7) | Windows↔Windows 双向 `UNSUPPORTED_PEER_PLATFORM`、不弹配对、不落库、提示文案、连接关闭、矩阵函数 | ✅ |
| `pairing_reject_cancel_identity_change` (10) | 接收方拒绝 → 双方 `USER_REJECTED` 不落库；发起方本地取消；对端证书变化 → `changed=True` 重新确认并更新指纹 | ✅ |
| `http_explore_protocol` (9) | `/api/device/info` 200、未配对 `/api/manifest` 401、探索关闭拒绝新连接且已有连接保留、恢复后可再连、原始 WebSocket 下协议版本不符返回 `PROTOCOL_VERSION_UNSUPPORTED` | ✅ |
| `qt_ui` (11) | 同步弹窗构建、本机信息/端口、探索开关切换、发现列表（Android 显示、Windows 隐藏）、配对确认弹窗、跨线程桥接确认、通知透传 | ✅ |

```
RESULT: 72 passed, 0 failed
```

原有播放器回归（确保未破坏原功能）：

```bash
py -3 tools/run_tests.py          # 预期 217 passed, 0 failed（结果见 README 验证记录）
```

## 2. 真机验证（Windows 10/11 PC `192.168.137.1` ↔ vivo V2241A Android 16 `192.168.137.96`，同一 Wi-Fi 热点）

| 项目 | 结果 | 证据 |
|---|---|---|
| Windows 发现 Android（mDNS） | ✅ | PC 节点日志 `discovered=[('251435','android','192.168.137.96',18080,True)]` |
| Android 发现 Windows（NsdManager ↔ 纯 Python mDNS 响应器） | ✅ | 手机界面显示 `156897 (Windows) 192.168.137.1:18080 · 在线`（多网卡 A 记录修正后） |
| Windows 主动连接 Android（TLS + WS + 挑战签名 + 配对） | ✅ | 两端配对弹窗/自动确认确认码一致（583265），双方写库 `paired=1`，状态 CONNECTED |
| Android 应用安装/升级（保留数据与配对） | ✅ | `pm install -r` 升级 v1.8.0 (11)，原有 14 首歌曲与配对记录保留 |
| 已配对重连免确认 | ✅ | PC 重新连接手机直接 `CONNECTED`，两端无配对弹窗 |
| 心跳与连接稳定性（30s 周期） | ✅ | 连接保持 >60s 无断开（跨过多个心跳周期） |
| 5 分钟业务空闲自动断开（真实设备） | ✅ | 手机作为客户端经隧道连接于 14:47:01 建立，空闲 300s 后 14:52:41.400 手机日志 `close 773ce758-… code=IDLE_TIMEOUT msg=空闲超时 sendClose=true`，手机界面提示「连接空闲 5 分钟，已自动断开：空闲超时（IDLE_TIMEOUT）」；PC 侧收到 WS close 帧记录 `CONNECTION_CLOSED 对端关闭了连接`（PC 自身空闲计时器仅晚约 0.3s，由手机先触发关闭；PC 自身 `IDLE_TIMEOUT` 由自动化短计时用例覆盖） |
| Android 主动连接 Windows（真实 Wi-Fi） | 历史（v1.8.0） | 当时被 PC Windows 防火墙公用配置阻止 `python.exe` 入站；v1.8.3 起手机端不支持主动连接 PC，仅 PC 主动连接手机 |
| Android 作为客户端（TLS 客户端 + WS 掩码 + 已配对重连） | ✅（adb reverse 隧道） | `adb reverse tcp:18081 tcp:18080` 后手机手动连 `127.0.0.1:18081` → PC 日志 `CONNECTED peer=251435(android)`，手机显示「已连接：156897（Windows）」 |
| HTTP API | ✅ | PC 用 TLS 请求手机：`/api/device/info` → 200 设备信息；`/api/manifest` → 401 `UNAUTHORIZED` |
| 配对弹窗 UI（真机） | ✅ | 显示对端名称/平台/IP/UUID、6 位等宽大字确认码、身份变化警告；接受后双方连接 |
| Windows ↔ Windows 拒绝 | ✅（自动化） | 双 Python 节点模拟，非真机（无第二台 Windows）；代码路径与平台无关 |
| Android ↔ Android | 放弃测试 | 仅一台真机；按用户要求放弃双机真机互测 |

## 3. 规格验收清单对照（仅阶段 1 范围）

| 验收项 | 状态 |
|---|---|
| Windows 发现列表只展示 Android 设备 | ✅ 自动化 + 真机界面 |
| Windows 能发现 Android / Android 扫描仅显示 Android（不显示 PC） | ✅ 真机（v1.8.3） |
| 支持手动 IP 连接 | ✅ 两端界面 + 真机（手机端主动连 PC 被拒绝，PC 主动连手机正常） |
| PC 主动连接 Android 建立连接（PC 为 TLS 客户端，手机为服务端） | ✅ 真机（v1.8.3，免确认重连） |
| Windows↔Windows 连接请求被拒绝（`UNSUPPORTED_PEER_PLATFORM`） | ✅ 自动化 |
| 首次连接需要用户确认配对（两端显示确认码） | ✅ 自动化 + 真机截图 |
| 已配对设备验证对端身份（证书指纹固定 + 挑战签名） | ✅ 自动化 + 真机 |
| 身份变化要求重新确认 | ✅ 自动化（`changed=True`） |
| HTTP 与 WebSocket 共用端口 18080 | ✅ 真机 |
| 心跳 30s 存活检测、不重置业务空闲计时 | ✅ 自动化（短计时）+ 真机 30s 心跳稳定 |
| 业务空闲 300s 自动断开；活动任务不中断 | ✅ 自动化（短计时）+ 真机空闲 300s 触发 `IDLE_TIMEOUT`（见 §2） |
| 探索开关关闭：停止广播/扫描、拒绝新连接、已有连接保留 | ✅ 自动化（节点级）+ 真机开关 UI |
| SQLite 保存设备、配对、索引/任务表结构 | ✅ 两端建表，设备/配对准入使用 |
| 未配对设备不能读取 Manifest/传输文件 | ✅ `/api/manifest` 401（真机 + 自动化） |
| 手动增量同步（Manifest / 会话令牌 / 流式传输 / SHA-256 校验提交 / 冲突命名 / 单连接 / 绿红状态） | ✅ 真机 v1.8.3：PC 点击「同步」从手机增量拉取 14 个音频文件成功（全程 PC 出站，无需防火墙入站）；手机端扫描不到 PC、不支持主动连接/断开 PC、PC 连入时同步按钮禁用且不显示同步面板 |

> 阶段 2–3 / 阶段 3 的扩展项（SAF 授权、前台服务通知、大文件 2GB、Android ↔ Android 双机真机互测、后台同步、断线重连重扫、双向合并等）**已放弃，不实现、不测试**。

## 4. 未解决 / 已知问题

1. Android 侧未做 NSD 发现项在线超时：仅依赖 `onServiceLost`，桌面节点非正常退出后可能残留离线条目（短时）。
2. Android `SyncActivity` 的配对确认依赖 Activity 存活；后台无 Activity 时无人确认会按 90s 超时拒绝。
