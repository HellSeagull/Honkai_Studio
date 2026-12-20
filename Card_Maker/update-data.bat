@echo off
rem Gets or updates the Star Rail game data Card Maker needs (new characters, light cones, relics).
rem The first time, Card Maker's own page downloads it too; after that, run this only when a new game version is out.
rem Without git: downloads only the new or changed files from GitHub (cardmaker\download.py).
rem An older install that has data\StarRailRes as a git checkout keeps using git.
setlocal
cd /d "%~dp0"
if exist "data\StarRailRes\.git" (
    where git >nul 2>nul
    if errorlevel 1 (
        echo data\StarRailRes is a git checkout but git is not installed.
        echo Install git, or rename data\StarRailRes and run this again to download it without git.
        goto :end
    )
    pushd "data\StarRailRes" && git pull --depth 1 & popd
    if exist "data\enka-api-docs\.git" (
        pushd "data\enka-api-docs" && git pull --depth 1 & popd
    )
    goto :end
)
if not exist "..\.venv\Scripts\python.exe" (
    echo Honkai Studio is not set up yet: start "Honkai Studio.bat" once, then run this again.
    goto :end
)
"..\.venv\Scripts\python.exe" -m cardmaker.download
:end
pause
