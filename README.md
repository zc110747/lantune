<div align="center">

# LanTune

**Local-first music players for Android & Windows, with link-to-audio extraction and LAN incremental sync**

![Android](https://img.shields.io/badge/Android-Java-3DDC84?logo=android&logoColor=white)
![Windows](https://img.shields.io/badge/Windows-Python%203.13-0078D4?logo=python&logoColor=white)
![License](https://img.shields.io/badge/license-MITNC--1.0-blue)

</div>

LanTune 是一套**本地优先**的音乐工具集：把视频链接转成音频、在 Android 手机与 Windows 桌面播放本地曲库，并在同一局域网内按需做增量音乐同步。各端相互独立，可单独构建与使用；无需账号、云端或第三方 SDK。

## 组件一览

| 组件 | 目录 | 说明 | 技术栈 |
|---|---|---|---|
| **Windows 音乐提取器** | [`windows/`](windows/README.md) | 视频链接 / 分享文本（自动提取网址，支持 `b23.tv` 短链）→ 下载完整视频 → 提取音轨 → 按标题命名输出 **WAV（默认）/ MP3**，GUI 与 CLI 共用核心 | Python + PySide6 + yt-dlp + 随附 ffmpeg |
| **Windows 桌面播放器** | [`windows/player/`](windows/player/README.md) | Android 播放器的桌面复刻：顶部三 Tab（主页 / 播放 / 歌单）+ 右上设置；本地文件 / 文件夹 / B 站链接导入（导入前三字段确认）、主页平铺歌曲、歌单（我喜欢 / 最近播放 20 首 / 自建）、在线歌词与手动偏移、状态记忆、浅色 / 深色主题 | Python + PySide6（QtMultimedia）+ 复用 `windows/runtime/ffmpeg` |
| **Android 音乐播放器** | [`android/`](android/README.md) | 本地播放、B 站链接 / 分享导入（批量、指定目录、WAV / MP3、封面抓取、中间文件清理）、后台播放与通知栏 / 锁屏控制、进度记忆、底部三 Tab、歌单、多级目录、在线歌词、耳机拔出暂停、浅色 / 深色主题 | 原生 Java，无 Gradle 直出签名 APK（MP3 编码内置纯 Java jump3r） |
| **局域网同步（v1.8.3）** | `windows/player/app/lan_sync.py` + `android/.../LanSync.java` | 同一 Wi-Fi 下 **Android ↔ Android 对等同步** + **PC 工具端单向拉取 Android 手机音乐**；mDNS 发现、TLS 自签证书指纹固定、首次配对确认码、30s 心跳、300s 空闲断开、单连接限制 | 两端纯标准库 / 平台 API，无 Rust、无额外依赖 |

## 核心特性

- **链接转音频**：支持 B 站 `BV` / `av` / `b23.tv` 短链与带标题的分享文本；多 P 可选单 P 或全部；按完整视频标题命名，写入歌曲名 / 歌手元数据与封面，临时文件自动清理。
- **曲库与歌单**：本地音频（MP3 / WAV / FLAC）导入、搜索排序、多选批量、重命名与元数据同步；歌单只存相对路径链接（去重），「我喜欢」+「最近播放（≤20）」+ 自建歌单。
- **同步歌词**：网易云公开接口检索（10s 预算、多候选、本地缓存、离线不查找）、逐行高亮滚动、点击跳转，±0.25s 手动偏移随缓存保存。
- **手动局域网同步**：无自动同步；Android ↔ Android 互连后点击「同步」发送本机音乐；PC 仅发现 Android 并可配对 / 主动连接，点击「同步」以 SHA-256 增量拉取手机音乐（同路径不同内容保留 `(from-设备名)` 副本，不覆盖不删除，全程 PC 出站，无需放行防火墙入站）。协议与实现见 [`docs/architecture.md`](docs/architecture.md)。
- **开箱即用**：Windows 端自带 ffmpeg；Android 端仅用系统 API；两端均支持浅色 / 深色主题。

## 项目结构

```
lantune/
├── windows/                   # Windows 音乐提取器 + 桌面播放器
│   ├── app/                   #   提取器：core.py / ui.py / cli.py
│   ├── player/                #   桌面播放器：main.py / app/ / tools/run_tests.py, run_sync_tests.py
│   ├── runtime/ffmpeg/        #   随附 ffmpeg.exe + ffprobe.exe + dll（两端共用）
│   ├── main.py / start.bat / build.bat / README.md
├── android/                   # Android 本地音乐播放器（原生 Java）
│   ├── app/src/main/          #   Java 源码 + res 布局/图标
│   ├── build.mjs              #   aapt2 + javac + d8 + zipalign + apksigner 构建脚本
│   ├── project.json           #   包名 com.musicplayer / v1.8.3 / versionCode 14
│   └── README.md
├── docs/                      # 局域网同步规格与测试记录
│   ├── architecture.md  protocol.md  database.md
│   ├── sync-algorithm.md  android-platform.md  test-plan.md
├── release/                   # 发布产物目录（不入库，由构建脚本生成）
│   ├── android/               #   签名 APK 与 build-info.json
│   └── windows/               #   MusicExtractor/ 与 MusicPlayer*.exe
├── LICENSE.txt
└── README.md
```

## 快速开始

### 使用已构建产物

最新发布产物（v1.8.3）放在 `release/`，该目录**不入库**，可通过构建脚本生成或从 GitHub Releases 下载：

| 平台 | 运行方式 |
|---|---|
| Android | 安装 `release/android/MusicPlayer-v1.8.3.apk`（`adb install -r release/android/MusicPlayer-v1.8.3.apk`），或安装 Releases 中的 APK |
| Windows 桌面播放器 | 运行 `release/windows/MusicPlayer-v1.8.3.exe`（单文件，内嵌 PySide6 + ffmpeg + 应用图标，约 86 MB）；数据目录默认 `%LOCALAPPDATA%\MusicPlayerDesktop` |
| Windows 音乐提取器 | 运行 `release/windows/MusicExtractor/MusicExtractor.exe`（目录式打包，内含运行时与 ffmpeg） |

### 从源码运行

```bash
# Windows 音乐提取器（依赖见 windows/requirements.txt）
cd windows
py -3 main.py
py -3 -m app.cli "<url>" -f wav --first        # 命令行模式

# Windows 桌面播放器（依赖见 windows/player/requirements.txt）
cd windows/player
py -3 main.py

# Android 播放器：用 build.mjs 直接构建并安装
cd android
node build.mjs --install
```

## 构建

所有构建产物统一输出到仓库根目录的 `release/android` 与 `release/windows`（已加入 `.gitignore`）：

```bash
# Android：签名 APK → release/android/MusicPlayer-v<version>.apk
node android/build.mjs

# Windows 音乐提取器 → release/windows/MusicExtractor/
windows\build.bat

# Windows 桌面播放器单文件 → release/windows/MusicPlayer.exe
windows\player\build_player.bat
```

Android 构建需要 JDK 17+ 与 Android SDK（build-tools + platform `android-34`），脚本自动探测 `JAVA_HOME` / `ANDROID_HOME`；Windows 构建需要系统 Python 3.13 + PyInstaller。

## 测试

```bash
# Windows 桌面播放器回归测试（核心数据层 + UI 端到端）
cd windows/player && py -3 tools/run_tests.py

# 局域网同步测试（身份/证书、mDNS、配对、心跳、平台矩阵、Qt 弹窗）
cd windows/player && py -3 tools/run_sync_tests.py
```

## 文档

- [Windows 音乐提取器](windows/README.md) · [Windows 桌面播放器](windows/player/README.md) · [Android 音乐播放器](android/README.md)
- 局域网同步：[架构与状态](docs/architecture.md) · [协议](docs/protocol.md) · [数据库](docs/database.md) · [同步算法](docs/sync-algorithm.md) · [Android 平台实现](docs/android-platform.md) · [测试计划与真机结果](docs/test-plan.md)

## 许可证

[LICENSE.txt](LICENSE.txt) — MIT + NO CLAUDE License (`LicenseRef-MITNC-1.0`)。
Android 端 MP3 编码使用纯 Java 的 [jump3r](https://github.com/pschatzmann/jump3r)（LGPL v2.1+）；Windows 端随附 [FFmpeg](https://ffmpeg.org/) 9.1（LGPL v2.1+ 自编译共享库，无 GPL 组件）。构建口径、许可证全文与源码获取见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
