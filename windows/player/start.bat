@echo off
setlocal
cd /d "%~dp0"
set "PY=py -3"
where py >nul 2>nul
if errorlevel 1 set "PY=python"
%PY% -c "import PySide6, PySide6.QtMultimedia" >nul 2>nul
if errorlevel 1 goto missing_deps
%PY% main.py %*
set "RC=%ERRORLEVEL%"
goto finish

:missing_deps
echo Failed to start: PySide6 is not installed.
echo Install dependencies first:
echo     %PY% -m pip install -r requirements.txt
set "RC=1"
goto finish

:finish
echo.
if not "%RC%"=="0" (
    echo Music Player exited with code %RC%.
) else (
    echo Music Player closed.
)
pause
exit /b %RC%
