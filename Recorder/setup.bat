@echo off
rem One-time setup: Python environment + "Honkai Recorder" shortcuts. Afterwards, use the shortcut.
rem Python: 3.12 first (PyAudioWPatch has wheels for it), then 3.13, then any 3.12+ (py launcher, then PATH),
rem the same choice as Honkai Studio.bat. .venv\setup_failed.txt is written before the setup starts and deleted only
rem when it succeeds: a failure, or this window closed halfway, tells Honkai Studio to run this again.
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" goto :libs
echo Creating the Recorder's Python environment...
call :findpy
if not defined PY goto :nopy
echo Using %PY%
if not exist ".venv" mkdir ".venv"
echo setup not finished> ".venv\setup_failed.txt"
%PY% -m venv .venv || goto :venvfail
:libs
echo setup not finished> ".venv\setup_failed.txt"
echo Installing the Recorder's libraries...
".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :pipfail
del ".venv\setup_failed.txt" 2>nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0make_shortcuts.ps1" || echo Could not make the shortcuts: start the Recorder from Honkai Studio instead.
echo.
echo Done. Launch "Honkai Recorder" from the Desktop or Start menu, or from Honkai Studio.
pause
exit /b 0

:findpy
set "PY="
for %%v in (3.12 3.13 3) do if not defined PY (
    py -%%v -c "import sys; sys.exit(sys.version_info < (3, 12))" >nul 2>&1 && set "PY=py -%%v"
)
if not defined PY python -c "import sys; sys.exit(sys.version_info < (3, 12))" >nul 2>&1 && set "PY=python"
exit /b 0

:nopy
echo.
echo The Recorder needs Python 3.12 or newer, and none was found.
for /f "delims=" %%i in ('py -3 --version 2^>nul') do echo Found %%i: too old.
for /f "delims=" %%i in ('python --version 2^>nul') do echo Found %%i on PATH: too old.
echo Install Python 3.12 from https://www.python.org/downloads/ with the default options, then try again.
pause
exit /b 1

:venvfail
rmdir /s /q .venv 2>nul
echo.
echo Could not create the Python environment (.venv) with %PY%. The message above says why.
pause
exit /b 1

:pipfail
echo pip install failed> ".venv\setup_failed.txt"
echo.
echo Could not install the Recorder's libraries: pip's message is above.
echo Check your internet connection, then start the Recorder again from Honkai Studio (or run setup.bat again).
pause
exit /b 1
