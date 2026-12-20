@echo off
rem Double-click to open Honkai Studio (Video Maker, BG Remover, Card Maker). First run creates the Python environment.
rem Python: 3.12 first (every library has wheels for it), then 3.13, then any 3.12+ (py launcher, then PATH).
setlocal
cd /d "%~dp0"
set "VPY=.venv\Scripts\python.exe"

rem Each mode's libraries: LIB_<group> = modules checked, PKG_<group> = what pip installs, USE_<group> = what needs them.
rem A new library goes into these lines (and its group into GROUPS). base first: the app can't start without it.
set "GROUPS=base ocr youtube cutout music"
set "LIB_base=numpy,PIL,imageio_ffmpeg"
set "PKG_base=imageio-ffmpeg numpy pillow"
set "USE_base=Honkai Studio itself"
set "LIB_ocr=winrt.windows.media.ocr"
set "PKG_ocr=winrt-runtime winrt-Windows.Media.Ocr winrt-Windows.Graphics.Imaging winrt-Windows.Storage.Streams winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Globalization"
set "USE_ocr=Recordings: reading cards and scores with Windows OCR"
set "LIB_youtube=googleapiclient,google_auth_oauthlib"
set "PKG_youtube=google-api-python-client google-auth-oauthlib google-auth-httplib2"
set "USE_youtube=Publish on YouTube"
set "LIB_cutout=cv2,onnxruntime,rembg,tkinterdnd2"
set "PKG_cutout=opencv-python-headless onnxruntime-directml rembg tkinterdnd2"
set "USE_cutout=BG Remover, and dropping pictures on the window"
set "LIB_music=librosa"
set "PKG_music=librosa"
set "USE_music=Music Video"

if exist ".venv\Scripts\pythonw.exe" goto :libs
echo First run: setting up Honkai Studio, this takes a few minutes...
call :findpy
if not defined PY goto :nopy
echo Using %PY%
%PY% -m venv .venv || goto :venvfail

:libs
rem One check for every group (finds the modules without importing them: fast); prints the missing groups.
set "ARGS="
for %%g in (%GROUPS%) do call set "ARGS=%%ARGS%% %%g=%%LIB_%%g%%"
"%VPY%" -c "import importlib.util as u, sys; f = lambda m: all(u.find_spec('.'.join(m.split('.')[:i + 1])) for i in range(m.count('.') + 1)); print(' '.join(g for g, s, ms in (a.partition('=') for a in sys.argv[1:]) if not all(f(m) for m in ms.split(','))))" %ARGS% > ".venv\missing.txt" || call :checkfail
if defined BROKEN goto :broken
set "MISSING="
set /p MISSING=<".venv\missing.txt"
del ".venv\missing.txt" 2>nul
set "FAILED="
set "BASEFAIL="
for %%g in (%MISSING%) do if not defined BASEFAIL call :install %%g
if defined BASEFAIL goto :basefail
if not defined FAILED goto :start
echo.
echo Press a key to open Honkai Studio: the other modes work.
pause >nul
:start
start "" ".venv\Scripts\pythonw.exe" main.py %*
exit /b 0

:install
set "G=%~1"
call set "PKGS=%%PKG_%G%%%"
call set "USE=%%USE_%G%%%"
if /i "%G%"=="base" goto :pip
if not exist ".venv\failed-%G%.txt" goto :pip
echo Skipped the libraries for %USE%: they failed to install before.
echo    To try again, delete .venv\failed-%G%.txt and start Honkai Studio.
exit /b 0
:pip
echo.
echo Installing the libraries for %USE%...
"%VPY%" -m pip install %PKGS% && goto :pipok
if /i "%G%"=="base" set "BASEFAIL=1"
if /i "%G%"=="base" exit /b 1
echo pip install failed> ".venv\failed-%G%.txt"
echo.
echo ** Could not install the libraries for %USE%: pip's message is above. That part will not work.
echo    To try again, delete .venv\failed-%G%.txt and start Honkai Studio.
set "FAILED=1"
exit /b 0
:pipok
del ".venv\failed-%G%.txt" 2>nul
exit /b 0

:checkfail
rem The check itself failed (a package that breaks on import?): install every group, pip skips what is there.
"%VPY%" -c "pass" >nul 2>&1 || set "BROKEN=1"
echo %GROUPS%> ".venv\missing.txt"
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
echo Honkai Studio needs Python 3.12 or newer, and none was found.
for /f "delims=" %%i in ('py -3 --version 2^>nul') do echo Found %%i: too old.
for /f "delims=" %%i in ('python --version 2^>nul') do echo Found %%i on PATH: too old.
echo Install Python 3.12 from https://www.python.org/downloads/ with the default options, then start Honkai Studio again.
pause
exit /b 1

:venvfail
rmdir /s /q .venv 2>nul
echo.
echo Could not create the Python environment (.venv) with %PY%. The message above says why.
pause
exit /b 1

:broken
echo.
echo The Python environment in .venv does not run. Delete the .venv folder, then start Honkai Studio again.
pause
exit /b 1

:basefail
echo.
echo Could not install the libraries Honkai Studio needs to start (numpy, Pillow, imageio-ffmpeg): pip's message is above.
echo Check your internet connection, then start Honkai Studio again.
pause
exit /b 1
