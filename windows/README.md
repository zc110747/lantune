# LanTune — Windows 音乐提取器（视频 → WAV / MP3）

把视频网站链接变成以标题命名的音频文件：**下载完整视频 → 提取音轨 → 合成音频 → 按标题命名**，输出支持 **WAV（默认，无损）** 与 **MP3（有损，码率可选）**。
桌面界面（PySide6，深色极简）与命令行共用同一套核心逻辑；**不依赖 .NET，不依赖系统安装的 ffmpeg**（ffmpeg 与 dll 随程序放在 `runtime/ffmpeg/`）。

> 同目录的 [`player/`](player/README.md) 是 **Windows 桌面音乐播放器**（Android 端功能的桌面复刻：顶部三 Tab、本地/链接导入、歌单、同步歌词与偏移、状态记忆），自带 `start.bat` 与回归测试 `tools/run_tests.py`，ffmpeg 复用本目录的 `runtime/ffmpeg/`。本 README 只讲视频转音频提取器。

## 快速开始

| 方式 | 命令 | 说明 |
|---|---|---|
| 独立程序（推荐） | `..\release\windows\MusicExtractor\MusicExtractor.exe` | 免 Python 环境，已内置解释器、PySide6、yt-dlp、ffmpeg |
| 源码启动 | 双击 `start.bat`，或 `py -3 main.py` | 依赖装在系统 Python 3.13（`pip install -r requirements.txt`） |
| 命令行（源码） | `py -3 -m app.cli "<url>" [-o 目录] [-f wav\|mp3] [--bitrate 320] [--first] [--no-video]` | 便于批处理 / 脚本验证 |
| 命令行（独立程序） | `MusicExtractor.exe --cli "<url>" [-o 目录] [-f wav\|mp3] [--bitrate 320] [--report r.json] [--log x.log]` | 无控制台，日志写入 `--log` 文件 |
| 自检 | `MusicExtractor.exe --selftest out.json` | 输出打包信息、ffmpeg 路径等 JSON |
| 重新打包 | 双击 `build.bat` | PyInstaller 目录式打包，产物在 `..\release\windows\MusicExtractor\` |

命令行参数：`-f/--format wav|mp3`（默认 `wav`）、`--bitrate 128|192|256|320`（默认 `320`，仅 MP3）、`--sample-rate`、`--channels`、`--bit-depth 16|24`（仅 WAV）、`--first`（合集只取第 1 个）、`--no-video`（提取后删除中间视频）、`--cookies-browser` / `--cookies-file`。

## 界面说明

| 控件 | 默认 | 说明 |
|---|---|---|
| 视频链接 | 空 | 每行一个链接，支持 B 站、YouTube 等 yt-dlp 支持的站点；可直接粘贴带标题的分享文本（自动提取其中网址，如 `【标题】 https://b23.tv/xxxx`），支持 `BV` / `av` / `b23.tv` 短链 |
| 输出目录 | `D:\music` | 可改，不存在时自动创建 |
| 格式 | `WAV` | 可选 `WAV`（无损 PCM）或 `MP3`（libmp3lame） |
| 采样率 | `44100 Hz` | 可选 48000 / 22050 |
| 声道 | `立体声` | 可选 单声道 |
| 位深 | `16 bit` | 可选 24 bit（`pcm_s24le`）；**仅 WAV 可用**，选 MP3 时自动置灰 |
| 码率 | `320 kbps` | 可选 256 / 192 / 128；**仅 MP3 可用**，选 WAV 时自动置灰 |
| Cookies | `不使用` | 可选 Chrome / Edge / Firefox；高清或会员内容需要登录时使用 |
| 合集 | `全部处理` | 链接是合集（如多 P 视频）时全部处理，或改「仅第一个」 |
| 保留完整视频 | 勾选 | 视频作为中间文件放在 `输出目录\tmp\`；取消勾选则提取音频后自动删除视频 |
| 开始提取 / 取消 / 打开输出目录 | — | 取消在当前步骤边界生效（下载中立即中止，ffmpeg 进程会被终止） |

## 输出结构

```
D:\music\
├── 标题.wav 或 标题.mp3                        # 最终音频，按视频标题命名（非法字符替换为 _，最多 120 字）
├── 标题 (2).wav / 标题 (2).mp3                 # 同名文件已存在时自动加序号，不覆盖
└── tmp\                                        # 中间文件目录（自动创建）
    └── 标题 [BV1su4y1T7Sg_p1].mp4              # 完整视频（h264 + aac，合并为 mp4）
```

## 处理流程（app/core.py）

1. **解析链接**：每行先提取 `http(s)` 网址（兼容 B 站分享文本与 `b23.tv` 短链），再由 `yt-dlp` 探测。B 站合集链接（无 `?p=`）识别为 playlist：`全部处理` 展开为各分 P，`仅第一个` 只取第 1 个；带 `?p=N` 的链接只处理该分 P。
2. **下载完整视频**：格式 `bv*[vcodec^=avc1][ext=mp4]+ba[ext=m4a]/bv*[ext=mp4]+ba[ext=m4a]/bv*+ba/b`，优先 H.264 + AAC 以便通用播放，由自带 ffmpeg 合并为 mp4，保存到 `输出目录\tmp\`。
3. **提取音频**：`ffmpeg -vn -map 0:a:0 -map_metadata -1` 输出，进度由 `-progress pipe:1` 的 `out_time_us` 推算。
   - WAV：`-acodec pcm_s16le|pcm_s24le -ar 44100 -ac 2`
   - MP3：`-acodec libmp3lame -b:a 320k -ar 44100 -ac 2`
4. **按标题命名**：`yt-dlp` 返回的 `title` 清洗 Windows 非法字符（`<>:"/\|?*`、控制字符）后作为文件名，扩展名随格式为 `.wav` / `.mp3`。

## 自带 ffmpeg

- 位置：`runtime/ffmpeg/`，含 `ffmpeg.exe`、`ffprobe.exe`、`COPYING.LGPLv2.1` 与 7 个运行库 dll（`avcodec-63`、`avdevice-63`、`avfilter-12`、`avformat-63`、`avutil-61`、`swresample-7`、`swscale-10`），已带 `libmp3lame`，总计约 36 MB。
- 来源：FFmpeg **9.1** LGPL v2.1+ 自编译 shared 构建（无 `--enable-gpl` / `--enable-version3` / `--enable-nonfree`，静态链入 libmp3lame 3.100 与 zlib 1.3.1）；构建口径与合规说明见 [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)。
- 解析顺序：`runtime/ffmpeg/ffmpeg.exe`（或打包后的 `_internal/runtime/ffmpeg/ffmpeg.exe`）→ 仅当不存在时才回退 PATH。运行时不读取系统 ffmpeg。
- 打包后位于 `release\windows\MusicExtractor\_internal\runtime\ffmpeg\`，随 exe 一起分发整个 `MusicExtractor` 文件夹即可。

## 验证记录（本机实测，2026-12-21）

| 用例 | 入口 | 结果 | 耗时 |
|---|---|---|---|
| 合集链接 + 仅第一个（p01） | 源码 CLI `--first`，输出 `D:\music` | 成功。视频 28.3 MB，WAV 35.8 MB；ffprobe：`pcm_s16le / 44100 Hz / 2 ch / 16 bit`，202.99 s（视频源 203.05 s） | 15.9 s |
| 同一链接重复运行 | 源码 GUI（开始按钮 → 进度 → 完成） | 成功，状态栏「完成：成功 1」，自动生成 `… (2).wav`，不覆盖旧文件 | 4.5 s |
| 打包版 + `?p=3` + 保留视频 | `MusicExtractor.exe --cli`（默认 WAV） | 成功。`tmp\…[BV1su4y1T7Sg_p3].mp4`（24.0 MB，h264 1280×720 + aac），WAV 30.5 MB / 172.71 s | 8.0 s |
| 打包版 + `?p=4` + `--no-video` | `MusicExtractor.exe --cli` | 成功。WAV 28.7 MB / 162.56 s；`tmp\` 目录保留且为空（视频已删） | 5.9 s |
| 源码 CLI + `-f mp3 --bitrate 192`（p05） | `py -3 -m app.cli`，`--no-video` | 成功。MP3 3.70 MB；ffprobe：`mp3 / 44100 Hz / 2 ch / 192 092 bps`，153.92 s（标题 02:34） | 9.7 s |
| 源码 CLI 默认格式（p06） | `py -3 -m app.cli`，`--no-video` | 成功。默认输出 WAV 26.1 MB；`pcm_s16le / 44100 Hz / 2 ch / 16 bit`，147.95 s（标题 02:28） | 6.7 s |
| 打包版 + `-f mp3 --bitrate 320`（p07） | `MusicExtractor.exe --cli`，`--no-video` | 成功。MP3 7.37 MB；`mp3 / 44100 Hz / 2 ch / 320 129 bps`，184.06 s（标题 03:04） | 8.7 s |
| 打包自检 | `MusicExtractor.exe --selftest` | `frozen=true`，`ffmpeg_bundled=true`，yt-dlp 2026.12.12，PySide6 6.12.1 | — |

> 测试链接为 26 集合集 `BV1su4y1T7Sg`；以上仅抽取其中若干分 P 验证。未登录时 B 站最高 720P（1080P / 会员清晰度需在界面选择 Cookies 浏览器）。

## 目录结构

```
windows/
├── main.py                 # 入口：GUI / --cli / --selftest
├── app/
│   ├── core.py             # 核心：解析 → 下载完整视频 → ffmpeg 提取 WAV/MP3 → 标题命名
│   ├── cli.py              # 命令行前端
│   └── ui.py               # PySide6 深色界面 + 工作线程
├── assets/                 # 界面小图标（对勾、下拉箭头）
├── runtime/ffmpeg/         # 自带 ffmpeg.exe / ffprobe.exe / dll（含 libmp3lame）
├── requirements.txt
├── start.bat / build.bat
└── (打包产物在仓库根 release/windows/MusicExtractor/，不入库，可由 build.bat 重建)
```

## 常见问题

- **选 MP3 后位深置灰、选 WAV 后码率置灰**：正常联动，位深只对 WAV 有意义，码率只对 MP3 有意义。
- **高清 / 会员视频下载失败**：在界面「Cookies」选择已登录 B 站的浏览器（Chrome / Edge / Firefox），或用 `--cookies-browser` / `--cookies-file`。
- **想只下一个分 P**：链接带 `?p=N`，或界面「合集」选「仅第一个」。
- **视频文件名里的 `[BV…_p1]`**：yt-dlp 模板 `%(title)s [%(id)s].%(ext)s`，用于避免合集内同名覆盖；音频文件不受影响。
