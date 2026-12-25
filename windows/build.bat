@echo off
setlocal
cd /d "%~dp0"
echo Building MusicExtractor (one-folder bundle with bundled ffmpeg)...
py -3 -m PyInstaller --noconfirm --clean --windowed --name MusicExtractor --distpath "..\release\windows" --workpath "build" --specpath "." --add-data "runtime/ffmpeg;runtime/ffmpeg" --add-data "assets;assets" main.py
if errorlevel 1 (
    echo.
    echo BUILD FAILED. Install build deps first:  py -3 -m pip install -r requirements.txt
    pause
    exit /b 1
)
echo.
echo BUILD OK: ..\release\windows\MusicExtractor\MusicExtractor.exe
pause
exit /b 0
