# 桌面音乐播放器（Windows / PySide6）

把 Android 端播放器的功能与交互按 **Windows 桌面软件的使用逻辑** 复刻：顶部导航（主页 / 播放 / 歌单）+ 右上角设置，本地音乐库、B 站链接导入、歌单、同步歌词与手动偏移全部保留；**不做应用内分享导入，导入统一走「设置」**。v1.8.0 起顶栏新增 **局域网同步** 图标（阶段 1：发现 / 配对 / TLS 连接 / 心跳 / 5 分钟空闲断开，实现见 `app/lan_sync.py` 单文件，纯标准库无第三方依赖）。

## 快速开始

| 方式 | 命令 | 说明 |
|---|---|---|
| 启动脚本 | 双击 `start.bat` | 纯 ASCII，任何退出路径都会 `PAUSE`；缺依赖会提示安装命令 |
| 源码启动 | `py -3 main.py [--data-dir DIR] [--folder REL] [--no-restore]` | 依赖装在系统 Python 3.13 |
| 安装依赖 | `py -3 -m pip install -r requirements.txt` | `PySide6-Essentials` + `PySide6-Addons`（QtMultimedia 在 Addons） |
| 单文件打包 | 双击 `build_player.bat`（或见下方命令） | PyInstaller **onefile + windowed**，内嵌 PySide6 与 `runtime/ffmpeg`，产物 `release/windows/MusicPlayer.exe`（约 86 MB，单文件；忽略入库） |
| 回归测试 | `py -3 tools/run_tests.py`（可加 `--core-only` / `--ui-only`） | 自建临时数据目录，离线运行，输出 PASS/FAIL 计数 |
| 局域网同步测试 | `py -3 tools/run_sync_tests.py` | 临时目录 + 127.0.0.1，覆盖身份/证书、mDNS 编解码、配对、心跳/空闲、平台矩阵、HTTP、Qt 同步界面（72 checks） |

- 数据目录默认 `%LOCALAPPDATA%\MusicPlayerDesktop`，可用 `--data-dir` 或环境变量 `MUSICPLAYER_DATA_DIR` 覆盖。
- ffmpeg / ffprobe 复用 `windows/runtime/ffmpeg/`（源码运行时自动向上查找；若单独拷贝 `player/` 出去，把 `runtime/ffmpeg` 放到 `player/runtime/ffmpeg` 或 `player/` 同级目录）。
- 主题默认浅色，设置里切换深色后立即生效并持久化（`settings.json`）。

## 界面与功能

```
┌────────────────────────────────────────────────────────────┐
│ [图标] 音乐播放器   [主页] [播放] [歌单]          ⚙ 设置   │  ← 顶部导航栏
├────────────────────────────────────────────────────────────┤
│  页面内容（主页 / 播放 / 歌单）                            │
├────────────────────────────────────────────────────────────┤
│  [封面] 歌名/歌手                    ⏸  ⏭                 │  ← 底部迷你播放条（仅播放中/有曲目时）
└────────────────────────────────────────────────────────────┘
```

| 模块 | 说明 |
|---|---|
| 顶部导航 | **主页 / 播放 / 歌单** 三个 Tab 固定在窗口顶部（不在底部）；右侧齿轮打开设置；底部是迷你播放条，点击回到播放页 |
| 主页 | **平铺歌曲列表（无目录导航，递归加载子目录歌曲）**；右上 **搜索**（音乐名称 / 歌曲名称 / 歌手 / 文件名）、**排序**（默认 / 名称 / 歌手 / 时长）、**多选**（全选 / 收藏到歌单 / 批量删除）；右键歌曲：**重命名 / 歌词 / 添加到歌单 / 删除 / 多选 / 歌曲信息**；空库显示「导入音乐」入口 |
| 播放页 | 唱片封面（有歌词时缩小并显示同步歌词，无歌词恢复大唱片）；歌名 / 歌手；模式（顺序 → 单曲循环 → 随机）；上一首 / 播放暂停 / 下一首 / **下一首右侧心形收藏**；进度条可拖动（时间随拖动预览）；**可选歌词** 打开歌词备选；右上「播放队列」可跳转任意队列曲目；**播放页任意空白处上滑下一首 / 下滑上一首**（位移 ≥ 48px 且纵向优先，不干扰按钮和进度条） |
| 歌词手动偏移 | 歌词面板**右侧竖排**：上 `＋` / 中间偏移值（`+0.25s`、`0.00s`、`-0.50s`）/ 下 `－`，每步 **0.25 秒**、上限 **±30 秒**；`＋` 让歌词快进（更早出现），`－` 减慢（更晚出现）；偏移写入该曲歌词缓存 JSON 的 `offsetMs`，切歌/重启后自动恢复；点击歌词行跳转会**扣除偏移** |
| 歌单 | 固定 **「我喜欢」**（心形维护）、**「最近播放」**（自动记录最近 20 首、去重、最新在前、只允许移除/清空）、**自建歌单**；右上 `＋ 新建歌单`、点空白处也可新建；歌单行右键或右侧 `…`：打开 / 重命名 / 清空 / 删除；详情页可「＋ 添加歌曲」（从主页选择，**已在歌单中的不会出现在候选里**）、**鼠标悬停歌曲显示删除按钮**、返回；歌单内点击歌曲**在歌单内循环**，主页点击歌曲在主页列表循环 |
| 设置 | **导入文件（可多选）**、**导入文件夹（递归）**、**链接导入（B 站视频链接 / 分享文本）**；链接导入输出格式 `WAV`（默认，无损 PCM 16-bit + WAV INFO 标签）/ `MP3`（320 kbps，ID3v2.3）；主题 浅色 / 深色；清空播放列表 |
| 导入确认 | 本地文件、文件夹、链接导入都有确认弹窗，每条音频 **三个可编辑字段**：`歌曲名`（列表显示）/ `歌曲名称`（歌曲信息里的歌曲名称）/ `歌手/作曲`；默认值取自解析结果，留空回退到解析值 |
| 链接导入 | 支持 `bilibili.com/video/BV…`、`av…`、多 P（可勾选全部或只导第 1 P）、`b23.tv` 短链、带标题的分享文本；目标目录用目录选择器（可多级、可新建目录）；封面自动抓取并缓存；中间文件自动清理；进度显示在顶栏 |
| 重命名歌曲 | 弹窗含 **歌曲名 + 歌手/作曲** 两个输入框；改歌曲名会重命名本机文件（保留扩展名与目录），并把该曲的 **音乐名称与歌曲名称同步为新名字**、`歌手/作曲` 同步；只改歌手不影响歌曲名；正在播放的歌曲会先释放文件锁、重命名后续播 |
| 歌曲信息 | 音乐名称 / 歌曲名称 / 歌手作曲 / 时长 / 格式 / 大小 / 文件名 / 收藏状态 |
| 元数据存储 | 覆盖值写在 `data/meta.json`（键为相对音乐目录的 POSIX 路径），随重命名 / 移动 / 目录重命名迁移；本地导入不改写原文件标签（与 Android 一致），链接导入会写入 WAV INFO / MP3 ID3 标签 |
| 最近播放 | 真正开始播放时记录（暂停/恢复不重复记），上限 20，最新在前，去重；删除歌曲时从所有歌单 / 收藏 / 最近播放移除 |
| 主题 | 浅色（默认）/ 深色，全部自绘控件（圆按钮、唱片、歌词、列表行、弹窗）跟随主题配色；切换后写回 `settings.json` |
| 状态记忆 | 每 5 秒与切歌/关闭时保存当前曲目、进度、所在目录；下次启动恢复到上次曲目**暂停态**并定位进度（`--no-restore` 可关闭） |
| 局域网同步（v1.8.3） | 顶栏 **sync 图标** → 「局域网同步」弹窗：本机设备名 / UUID / 端口、**设备探索开关**、发现列表（只显示 Android 设备）、已配对列表、手动 IP + 端口连接、状态行；设备状态只显示 **已连接（绿）/ 未连接（红）**；**一次只允许连接一个设备**，连接/连接中时其它设备的「连接」按钮灰掉；首次连接弹「配对确认」显示对端信息与 6 位等宽确认码（对端证书变化时红色警告）；已配对设备重连免确认；心跳 30s（不续期业务空闲）、业务空闲 300s 自动断开。**PC 只作工具端：可发起配对与连接，点击「同步」把已连接手机的音乐增量拉取到本机（Android → PC），无自动同步**，完成后自动刷新音乐库；全程 PC 出站连接，无需放行 Windows 防火墙入站。关闭弹窗只关 UI，服务、发现与已有连接保留 |

## 与 Android 端的对应关系

| Android | Windows 桌面 |
|---|---|
| 底部三 Tab | **顶部**导航栏（按需求放到上面） |
| 顶栏「设置」里的导入 | 右上角齿轮 → 设置 → 导入（**仅此入口，不做应用内分享导入**） |
| 应用内音量滑块（已移除，走系统媒体音量） | 无应用内音量，使用系统音量（任务栏音量合成器 / 媒体键） |
| 耳机拔出暂停 | 桌面端无对应行为 |
| 歌单歌曲左滑删除 | 列表行**悬停显示删除按钮**（Windows 鼠标逻辑），点击即移除无确认 |
| 播放页上下滑动切歌 | 鼠标按住上下拖动（相同阈值与方向：上滑下一首、下滑上一首） |
| 选中系统音频文件后「分享到播放器」 | 设置 → 导入文件 / 导入文件夹 |
| SAF 目录（创建 / 移动 / 重命名） | 本机音乐目录 `music/` 下的真实多级目录（目录重命名、删除空目录；新建目录在链接导入的目录选择器里） |
| SharedPreferences（歌单 / 覆盖元数据 / 设置 / 状态） | `data/` 下 JSON 文件 |

## 数据目录

```
%LOCALAPPDATA%\MusicPlayerDesktop\
├── music\                 # 音乐库（支持多级目录，原生 MP3 / WAV / FLAC）
├── covers\<sha1>.json     # 封面缓存（JSON 包装的图片字节，按相对路径哈希）
├── lyrics\<sha1>.json     # 歌词缓存：selected / offsetMs / candidates（含 LRC）
├── meta.json              # 列表名 / 歌曲名称 / 歌手覆盖值
├── playlists.json         # favorites / recent（≤20）/ 自建歌单
├── settings.json          # theme / importFormat / sortMode / playMode
├── state.json             # 上次曲目、进度、目录
├── sync.db                # 局域网同步 SQLite（kv / devices / 阶段 2 预留表）
├── sync\identity.json     # 同步身份：UUID、6 位设备名、RSA-2048 私钥与自签证书（首次打开同步弹窗时生成）
└── tmp\link_import\       # 链接导入临时目录（任务结束即清理）
```

- 歌词缓存只对当前缓存的歌词有效；**删除歌曲时同步删除歌词缓存（含偏移）与封面缓存**；重命名 / 移动 / 目录重命名时缓存与偏移随歌曲迁移；重新检索歌词会重建缓存并归零偏移。
- 离线（`MUSICPLAYER_OFFLINE=1` 或探测到 music.163.com 不可达）时不发起在线歌词检索，已缓存歌词与手动偏移仍可正常显示与调整；歌词检索最长 10 秒，候选切换按需补取 LRC。

## 代码结构

```
windows/player/
├── main.py                  # 入口：QApplication、字体/主题、MainWindow
├── start.bat                # 启动脚本（纯 ASCII，所有退出路径 PAUSE）
├── requirements.txt         # PySide6-Essentials / PySide6-Addons
├── app/
│   ├── paths.py             # 数据目录 / 缓存路径 / ffmpeg 查找
│   ├── store.py             # settings.json 与 state.json
│   ├── models.py            # Track / FolderInfo / PlaylistInfo / ImportSource / LinkPlan…
│   ├── tags.py              # ffprobe 时长、WAV LIST/INFO 读写、ffmpeg 写 WAV INFO
│   ├── library.py           # 音乐库：导入 / 元数据覆盖 / 目录 / 重命名 / 移动 / 删除 / 清空
│   ├── playlists.py         # 我喜欢 / 最近播放(20) / 自建歌单 CRUD 与迁移
│   ├── lyrics.py            # LRC 解析（时间轴 / 偏移标签 / 纯文本）
│   ├── lyrics_repo.py       # 网易云检索、候选排序、按需取词、缓存与 offsetMs
│   ├── covers.py            # 封面缓存与内嵌封面提取
│   ├── title_parser.py      # B 站标题 → 歌曲名 / 歌手（移植自 Android TitleParser）
│   ├── bili.py              # B 站链接解析（BV/av/短链/分P）、取流、ffmpeg 转码、封面
│   ├── theme.py             # 浅色/深色调色板与全局 QSS
│   ├── icons.py             # 矢量图标（QIcon / 自绘）
│   ├── widgets.py           # 圆按钮、唱片、歌词视图、ElidedLabel、缩略图、Toast
│   ├── row_list.py          # 自绘列表行（文件夹 / 歌曲 / 歌单，悬停删除、右键、选中）
│   ├── pages.py             # HomePage / PlayerPage / MiniPlayerBar / PlaylistsPage
│   ├── dialogs.py           # 导入确认 / 重命名 / 歌曲信息 / 设置 / 目录选择 / 链接导入 / 歌词备选 / 队列 / 歌单选择
│   ├── player.py            # PlaybackController（QMediaPlayer：队列、模式、seek、恢复、异常跳过）
│   ├── lan_sync.py          # 局域网同步单文件（身份/证书、SQLite、mDNS 响应+浏览、TLS HTTP/WS、配对、心跳/空闲、Qt 同步弹窗）
│   ├── workers.py           # 守护线程 + Qt 队列信号回到 UI 线程
│   └── main_window.py       # 主窗口：顶部导航、状态编排、设置与导入流程、菜单、持久化
└── tools/
    ├── run_tests.py         # 播放器回归测试（核心数据层 + UI 端到端）
    └── run_sync_tests.py    # 局域网同步回归测试（身份/证书 + mDNS + 连接/配对/心跳/空闲 + 平台矩阵 + Qt 界面）
```

## 验证记录（2026-12-24，本机 Windows，Python 3.13 + PySide6 6.12.1）

`py -3 tools/run_tests.py` 输出：

```
[PASS] title_and_lrc (12 checks)
[PASS] library_and_playlists (54 checks)
[PASS] bili_link_import (15 checks)
[PASS] lyrics_search (17 checks)
[PASS] ui_end_to_end (107 checks)
[PASS] ui_restore_and_close (12 checks)
RESULT: 217 passed, 0 failed
```

| 测试组 | 覆盖内容 |
|---|---|
| `title_and_lrc` | B 站标题解析（《》/角色标注/标题-歌手/标签清理）、LRC 时间排序、`[offset:]`、纯文本与空歌词 |
| `library_and_playlists` | WAV/MP3 导入与去重跳过、元数据覆盖、目录创建/移动/重命名及歌词缓存/封面/元数据/歌单迁移、重命名、删除清理、最近播放上限 20 与去重、歌单顺序与固定项、清空 |
| `bili_link_import` | 链接提取去重、模拟 B 站 view/playurl 接口 + 本地 HTTP 流，验证 WAV（INFO 标签）与 MP3（320k，ID3）转换、封面下载、进度文本、临时目录清理 |
| `lyrics_search` | 模拟网易云搜索/歌词接口：候选排序、优先同步歌词、缓存持久化、偏移保存、候选切换、离线不检索、重命名/删除时缓存与偏移迁移/移除 |
| `ui_end_to_end` | 真实窗口：顶部导航位置、本地文件/文件夹导入三字段编辑、搜索/排序、目录进入与重命名、播放与进度推进、迷你条、收藏心形、歌词面板与 ±0.25s 偏移缓存/恢复、重命名同步歌曲名称+歌手、歌单新建/添加（候选排除已有）/移除/重命名/删除、播放页拖动切歌、删除正在播放的歌曲、深浅主题持久化、清空播放列表 |
| `ui_restore_and_close` | 关闭后重启恢复到上次曲目暂停态与进度、播放中关闭窗口干净退出 |

> 限制与未覆盖：本机对 `api.bilibili.com` 的直连在当前环境不可用，因此 B 站真实网络联调未测（解析与转码链路通过模拟接口 + 本地音频流验证，与 Android 端使用的是同一套接口字段）；在线歌词同样用模拟网易云接口验证，真实网络检索取决于 music.163.com 可达性。界面通过离屏渲染截图检查过浅色/深色下的主页、播放页（有/无歌词与偏移）、歌单与各类弹窗布局。

## 局域网同步（v1.8.2）

- 入口：主窗口顶栏 `⚙` 左侧的 **同步图标**（`tooltip=局域网同步`）。首次打开时生成设备身份（RSA-2048 自签证书写入 `sync\identity.json`），启动 TCP `18080`（占用时 18081–18084）与 UDP 5353 mDNS `_music-sync._tcp` 响应/浏览。
- 发现：只展示 Android 设备（Windows 端按矩阵过滤 Windows 设备）；多网卡主机按查询来源接口返回可达 IP 的 A 记录。也可在底部「手动连接」输入对端 IP + 端口。
- 连接与配对：TLS（自签证书指纹固定 + `verify_identity` 挑战签名）→ `device_info` 校验 → 平台矩阵检查 → 首次配对两端显示同一 6 位确认码（`SHA-256("music-sync-pair|v1|nonce|fpA|fpB")` 派生）并各自确认；已配对设备校验证书指纹一致后直接 `CONNECTED`，指纹变化需重新确认（红色警告）。**单连接**：一次只允许与一台设备连接，连接/连接中时其它设备的「连接」按钮与手动连接按钮均灰掉（新入站 WS 也被拒绝），设备行状态仅「已连接（绿）/ 未连接（红）」。
- 计时：心跳 30s（`ping/pong` 不计入业务活动）；业务空闲 300s 自动断开并提示「连接空闲 5 分钟，已自动断开」；探索关闭只拒绝新连接，已有连接保留。
- **手动增量同步（手机 → PC）**：PC 主动连接已配对 Android 设备后点击「同步」才触发，**不会自动同步**；PC 仅从手机拉取音乐，不向手机推送。流程：`sync_request` 交换 Manifest → 以 PC 本地清单为基准按 SHA-256 / 路径比对生成增量拉取计划 → 独立 TLS 连接 `GET /api/sync/file?session&token&path`（token 与 session 校验、路径穿越防护、`.sync-*.part` 临时文件 + SHA-256 校验 + 原子提交）；同内容跳过，同路径不同内容保留两份（副本命名 `xxx (from-手机名).ext`），不覆盖不删除；全程 PC 出站连接，无需放行 PC 防火墙入站；完成后刷新音乐库。Android ↔ Android 之间仍为「点同步把本机音乐推送到对端」。
- 协议细节：[`docs/protocol.md`](../../docs/protocol.md)；数据库：[`docs/database.md`](../../docs/database.md)；同步算法：[`docs/sync-algorithm.md`](../../docs/sync-algorithm.md)；真机验证与防火墙说明：[`docs/test-plan.md`](../../docs/test-plan.md)、[`docs/android-platform.md`](../../docs/android-platform.md)。
- 模块与代码：单文件 `app/lan_sync.py`（核心 + Qt 弹窗，零第三方依赖）；`main_window.py` 仅新增顶栏按钮、懒启动节点、同步后刷新与关闭时 `stop()`，未改动播放/导入/歌单/歌词逻辑。
- 测试：`py -3 tools/run_sync_tests.py`；原回归 `py -3 tools/run_tests.py`。
- 真机（vivo V2241A Android 16 ↔ 本机 Windows，同一热点 192.168.137.x，v1.8.3 + `release/windows/MusicPlayer-v1.8.3.exe`）：PC 仅发现 Android 设备 ✅；手机扫描不显示 PC、已配对 PC 行仅「解除配对」、不主动连接/断开 PC、PC 连入时同步按钮禁用且不显示同步面板 ✅；PC 主动连接手机配对（确认码两端一致）✅；单连接灰按钮 + 绿/红状态徽标 ✅；桌面弹窗说明多行显示、按钮完整可见、小字移除「在线」✅；**PC 点击「同步」从手机增量拉取 14 首音频成功**（PC 本地文件由 1 个增至 15 个，全部 SHA-256 校验通过，全程 PC 出站，无需防火墙入站）✅。

## 单文件打包（release/windows/MusicPlayer-v1.8.3.exe）

直接双击 `build_player.bat` 即可（命令等价于下方，图标 `resources/app_icon.png` + `app_icon.ico` 与 Android 端一致；`--icon`/`--add-data` 用 `%~dp0` 绝对路径，因为相对路径按 `--specpath` 解析）：

```bat
:: 在 windows\player 下
py -3 -m PyInstaller --noconfirm --onefile --windowed --name MusicPlayer ^
  --icon "%~dp0resources\app_icon.ico" ^
  --distpath "..\..\release\windows" --workpath "build" --specpath "build" ^
  --add-data "%~dp0resources;resources" ^
  --add-data "%~dp0..\runtime\ffmpeg;runtime\ffmpeg" main.py
```

- 产物：`release/windows/MusicPlayer-v1.8.3.exe`（单个 exe，约 86 MB，PySide6 + QtMultimedia + FFmpeg 9.1 LGPL v2.1+ 共享库 + 统一应用图标全部内嵌，无外部依赖；`release/windows/` 与 `*.spec` 不入库）。FFmpeg 构建口径与许可证见 [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md)。
- 运行时 ffmpeg 通过 `paths.ffmpeg()` 在 PyInstaller `sys._MEIPASS/runtime/ffmpeg` 查找；数据目录仍为 `%LOCALAPPDATA%\MusicPlayerDesktop`（或 `--data-dir` 覆盖），首次解压到临时目录约需数秒。
- 打包自检：`MusicPlayer.exe --data-dir <临时目录> --self-check <输出.json>`（离屏启动主窗口 + 同步节点，校验内嵌 ffmpeg/ffprobe 与监听端口；结果 JSON 写入指定文件并退出）。本次实测：`frozen=true, ffmpeg=true, ffprobe=true, sync_started=true, sync_port=18080, window=[1160,840]`，耗时约 8.2s，`rc=0`。

## 不包含

- 自动同步、同步删除、Android 前台同步通知、SAF 授权、双向合并与阶段 2–3 扩展（已放弃测试；文件同步已实现为手动增量拉取，见上节与 `docs/sync-algorithm.md`）。
- 应用内音量滑块（系统音量控制）、耳机拔出暂停（Android 专属）。
- 安装包 / 单文件 exe（当前用 `start.bat` + 系统 Python 运行，ffmpeg 复用 `windows/runtime/ffmpeg`）。
- 均衡器、手动关键词搜索歌词、歌词全屏滚动编辑。
