# Android 平台实现说明（阶段 1）

## 1. 入口与界面

- 入口：主界面右上角设置 → **局域网同步（发现 / 配对 / 连接）** → `SyncActivity`（竖屏，与主界面一致的浅色 / 深色主题，`AppTheme.themeRes`）。
- 页面内容：本机设备卡片（6 位名称、协议版本、UUID、TCP 端口 / 服务 / 探索状态）、设备探索开关、发现的设备列表（名称/平台/IP:端口/在线/已配对徽标 + 连接/断开/连接中按钮）、已配对设备列表（连接/断开/解除配对）、手动 IP + 端口连接、底部状态行（已连接 / 连接中 / 未连接 + 最近事件）。
- 配对确认：`AlertDialog` 显示对端名称、平台、IP、UUID（身份变化时红色警告），确认码用 2.4 倍字号等宽加粗显示："接受配对" / "拒绝" / 取消均会唤醒挂起中的配对流程。
- 关闭界面（返回 / 切后台）只解绑 `Listener`，`LanSync` 单例、TCP 服务、NSD 注册与已有连接保留；进程被系统回收后按新启动处理（连接断开，需重连；配对记录持久化在 SQLite 中）。

## 2. 身份与 TLS（仅 JCA，无第三方库）

- 首次 `LanSync.get(ctx)`：`KeyPairGenerator("RSA").initialize(2048)` 生成密钥对；用 `Signature("SHA256withRSA")` 对手工 DER 编码的 TBSCertificate 签名生成自签 X.509 v3 证书（CN = `music-sync:<uuid>`）；UUID / 6 位随机设备名 / PKCS#8 私钥 / 证书 DER 存 SQLite `kv` 表（应用私有目录）。
- 服务器：`KeyStore("PKCS12")`（内存）装入私钥 + 自签证书 → `KeyManagerFactory` → `SSLContext("TLS")` → `SSLServerSocket` 绑定 `0.0.0.0:18080`（占用时尝试 18081–18084）。
- 客户端：`SSLContext("TLS")` + 自定义 `X509TrustManager`（不做 CA 链校验）→ `SSLSocket` 连接 → 读取对端证书 DER 计算 SHA-256 指纹，与 `device_info.cert` 比对；`verify_identity` 用 `Signature("SHA256withRSA")` 验证对端对 nonce 的签名（服务端无客户端证书，靠此步认证客户端私钥持有）。
- WebSocket：客户端帧加掩码、服务端帧不加掩码；支持 16/64 位长度帧、WebSocket 层 ping/pong/close 控制帧。

## 3. 发现：NsdManager

- `registerService`：服务类型 `_music-sync._tcp`，服务名 = 6 位设备名，端口 = 实际监听端口；TXT 属性（`setAttribute(String, String)`）：`uuid`、`name`、`platform=android`、`version=1.0.1`、`protocol=1`、`port`。
- `discoverServices("_music-sync._tcp", PROTOCOL_DNS_SD, listener)`；`onServiceFound` 加入串行 `resolveQueue`，一次只 `resolveService` 一个（避免 Android 并发解析失败），回调线程里更新 `discovered` 并通知主线程刷新。
- `onServiceResolved`：从 `NsdServiceInfo.getAttributes()` 读取 TXT（SDK 37 已移除旧的 `getAttribute(String)`，改用 `getAttributes()` 返回的 `Map<String, byte[]>`），`getHost()` 取 IP；`onServiceLost` 移除对应项。
- 实测：vivo V2241A（Android 16 / SDK 36）在 Windows 热点网段（192.168.137.96）能发现桌面端纯 Python mDNS 响应器（正确显示 `192.168.137.1:18080`，多网卡主机按来源接口返回 A 记录后不再显示不可达的 192.168.16.52），桌面端也能发现手机（251435 @ 192.168.137.96:18080）。

## 4. 权限与清单

`AndroidManifest.xml` 在原有权限基础上新增（原有 INTERNET / ACCESS_NETWORK_STATE 已足够 TCP/TLS，以下用于 Wi-Fi 多播/状态读取）：

- `android.permission.ACCESS_WIFI_STATE`
- `android.permission.CHANGE_WIFI_MULTICAST_STATE`

新增 `SyncActivity`（`exported=false`、竖屏、configChanges 与 MainActivity 一致）。

## 5. 已实现与待办

- 已实现手动增量同步（v1.8.3）：**Android ↔ Android** 互连后点「同步」把本机音乐发送到对端；**PC 工具端**主动连接手机后由 PC 点「同步」从手机增量拉取音乐（手机仅作文件服务端，不显示同步面板）。手机端扫描仅显示 Android，不主动连接/断开 PC（即使已配对），已配对 PC 行仅保留「解除配对」。读写应用私有 `files/music`，经 `sync_request / sync_accept` 交换 Manifest、`GET/PUT /api/sync/file` 凭会话令牌传输、`.part` + SHA-256 + 原子提交；PC 拉取全程 PC 出站连接，无需放行 PC 入站端口。
- SAF 音乐目录授权、前台服务与同步通知（阶段 2–3 / 阶段 3 扩展）**已放弃，不实现、不测试**；当前仅读写应用私有 `files/music`，服务随进程存活。
- 未实现 Android ↔ Android 真机互测（仅一台真机）；两端对等代码路径与协议已由桌面端模拟 android 对端的自动化测试覆盖。
- HTTP API：仅 `/api/device/info` 公开；`/api/sync/file` 仅在 `sync_accept` 后凭会话令牌访问；`/api/manifest` 与 `/api/sync/session|plan|cancel` 返回 `401/501`。

## 6. 构建与安装

```bash
# 在 android/ 目录（或仓库根运行 node android/build.mjs）
JAVA_HOME="D:/Software/Android_Studio/jbr" ANDROID_HOME="D:/Software/Android_Modules" node build.mjs
adb push ../release/android/MusicPlayer-v1.8.3.apk /data/local/tmp/mp.apk
adb shell pm install -r /data/local/tmp/mp.apk     # vivo 需在系统弹窗点「继续安装」
```

版本：`project.json` → `1.8.3` / `versionCode 14`；产物 `release/android/MusicPlayer-v1.8.3.apk`。

## 7. 实测注意事项

- 手机与 PC 需处于同一可互通局域网（本机为 Windows 移动热点：PC `192.168.137.1`，手机 `192.168.137.96`；用 `adb shell ip -4 addr show wlan0` 查看手机热点网段 IP）。
- **Windows 防火墙**：v1.8.3 起 PC 仅主动连接手机并 GET 拉取文件，全程出站连接，**无需放行 PC 入站 18080**；首次运行新 exe 时若弹出 Windows 安全警报，勾选允许访问即可。手机端不主动连接 PC，也无需 `adb reverse` 隧道。
- `adb shell svc power stayon true` 可在插线测试时保持屏幕常亮；测试结束后 `adb reverse --remove-all` 清理隧道。
