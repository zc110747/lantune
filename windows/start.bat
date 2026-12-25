@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 goto use_python
py -3 main.py
goto check_result
:use_python
python main.py
:check_result
if errorlevel 1 (
    echo.
    echo Failed to start. Install dependencies first:  pip install -r requirements.txt
    pause
    exit /b 1
)
echo.
echo Music Extractor closed.
pause
exit /b 0
