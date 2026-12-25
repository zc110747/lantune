# 第三方组件与许可证声明

本项目自有代码采用 [LICENSE.txt](LICENSE.txt)（MIT + NO CLAUDE License，`LicenseRef-MITNC-1.0`）。下列第三方组件按各自许可证分发，不因与本项目组合而改变本项目自有代码的许可证。

## FFmpeg（Windows 桌面端，LGPL v2.1 or later）

- **用途**：视频/音频解封装与解码、WAV/MP3 编码、元数据写入、`ffprobe` 时长探测（提取器与桌面播放器共用同一份 `windows/runtime/ffmpeg/`）。
- **版本与来源**：FFmpeg **9.1**，源码 <https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz>；许可证全文随二进制附带于 `windows/runtime/ffmpeg/COPYING.LGPLv2.1`，亦见 <https://ffmpeg.org/legal.html>。
- **构建口径**：2026-12-25 自编译 Windows x64 shared 构建（MinGW-w64 GCC 15.2.0），关键配置：

  ```text
  --enable-shared --disable-static --disable-debug
  --disable-gpl --disable-version3 --disable-nonfree
  --disable-autodetect --enable-avdevice --enable-indev=lavfi --disable-outdevs
  --enable-zlib --enable-libmp3lame --pkg-config-flags=--static
  --disable-doc --disable-ffplay --disable-iconv --disable-sdl2 --disable-libxcb --disable-xlib
  ```

  `configure` 自报 `License: LGPL version 2.1 or later`。未启用 `--enable-gpl`、`--enable-version3` 或 `--enable-nonfree`，不含 libx264 / libx265 等 GPL 组件；`libmp3lame` 3.100（LAME，LGPL v2.1+）与 zlib 1.3.1（zlib License）以静态库链入 FFmpeg DLL，winpthread/libgcc 亦静态链入，运行时仅依赖 7 个 FFmpeg DLL 与 Windows 系统 DLL。
- **分发形态**：动态链接（DLL），用户可独立替换同 ABI 的 LGPL 共享库；分发包内包含 `COPYING.LGPLv2.1` 与上述构建配置说明，对应源码可从 FFmpeg 官方地址获取。
- **覆盖范围**：`windows/runtime/ffmpeg/`、`release/windows/MusicExtractor/_internal/runtime/ffmpeg/` 以及 `release/windows/MusicPlayer*.exe` 内嵌的运行时。

## jump3r（Android 端，LGPL v2.1+）

- `android/app/libs/jump3r-1.0.5-min.jar`：纯 Java LAME 移植，仅用于 MP3 编码；许可证 LGPL v2.1+，源码 <https://github.com/pschatzmann/jump3r>。

## 其他运行依赖

- **PySide6 / Python / yt-dlp**：Windows 端从本机 Python 环境安装或由 PyInstaller 打包，不随本仓库源码分发；各自遵循 PySide6（LGPL v3 / GPL v3 / 商业许可）、PSF License、The Unlicense。
