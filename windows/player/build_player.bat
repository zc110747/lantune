@echo off
setlocal
cd /d "%~dp0"
echo Building MusicPlayer single-file exe (PySide6 + bundled ffmpeg)...
py -3 -m PyInstaller --noconfirm --clean --onefile --windowed --name MusicPlayer --icon "%~dp0resources\app_icon.ico" --distpath "..\..\release\windows" --workpath "build" --specpath "build" --add-data "%~dp0resources;resources" --add-data "%~dp0..\runtime\ffmpeg;runtime\ffmpeg" main.py
if errorlevel 1 (
    echo.
    echo BUILD FAILED. Install build deps first:  py -3 -m pip install -r requirements.txt pyinstaller
    pause
    exit /b 1
)
echo.
echo BUILD OK: ..\..\release\windows\MusicPlayer.exe
pause
exit /b 0
