@echo off
setlocal
rem Build the WebView2 Windows application from a prepared FFmpeg bundle.
cd /d "%~dp0.."
if not "%~1"=="" if /i not "%~1"=="install" goto :usage
if not "%~2"=="" goto :usage

set "PYTHON=.venv\Scripts\python.exe"
if not exist "%PYTHON%" goto :missing_python

if not defined VERYBAD_FFMPEG_DIR if defined VERYBAD_FFMPEG_ESSENTIALS_DIR set "VERYBAD_FFMPEG_DIR=%VERYBAD_FFMPEG_ESSENTIALS_DIR%"
if not defined VERYBAD_FFMPEG_MODE (
    if defined VERYBAD_FFMPEG_DIR (
        if exist "%VERYBAD_FFMPEG_DIR%\SHA256SUMS" (
            set "VERYBAD_FFMPEG_MODE=release"
        ) else (
            set "VERYBAD_FFMPEG_MODE=local"
        )
    ) else if exist "build\release-ffmpeg\SHA256SUMS" (
        set "VERYBAD_FFMPEG_MODE=release"
    ) else (
        set "VERYBAD_FFMPEG_MODE=local"
    )
)

if not defined VERYBAD_FFMPEG_DIR (
    if /i "%VERYBAD_FFMPEG_MODE%"=="release" (
        set "VERYBAD_FFMPEG_DIR=build\release-ffmpeg"
    ) else (
        set "VERYBAD_FFMPEG_DIR=build\local-ffmpeg"
    )
)

if /i "%VERYBAD_FFMPEG_MODE%"=="release" goto :check_release_ffmpeg
if /i "%VERYBAD_FFMPEG_MODE%"=="local" goto :check_local_ffmpeg
echo ERROR: VERYBAD_FFMPEG_MODE must be local or release.
exit /b 1

:check_local_ffmpeg
if not exist "%VERYBAD_FFMPEG_DIR%\ffmpeg.exe" goto :missing_ffmpeg
if not exist "%VERYBAD_FFMPEG_DIR%\FFmpeg-GPL-3.0.txt" goto :missing_ffmpeg
echo Using local FFmpeg from "%VERYBAD_FFMPEG_DIR%".
goto :check_node

:check_release_ffmpeg
for %%F in (
    ffmpeg.exe
    ffprobe.exe
    SHA256SUMS
    source\ffmpeg-9.1.tar.xz
    source\dav1d-1.5.3.tar.xz
    source\COPYING.LGPLv2.1
    source\LICENSE.md
    source\dav1d-COPYING
) do if not exist "%VERYBAD_FFMPEG_DIR%\%%F" goto :missing_ffmpeg
echo Using release FFmpeg from "%VERYBAD_FFMPEG_DIR%".

:check_node
set "VERYBAD_FFMPEG_ESSENTIALS_DIR=%VERYBAD_FFMPEG_DIR%"
rem Node.js нужен yt-dlp для решения n-challenge YouTube (EJS).
if not defined VERYBAD_NODE_EXE (
    for /f "delims=" %%N in ('where node.exe 2^>nul') do if not defined VERYBAD_NODE_EXE set "VERYBAD_NODE_EXE=%%N"
)
if not defined VERYBAD_NODE_LICENSE set "VERYBAD_NODE_LICENSE=%~dp0..\licenses\node\LICENSE"
if defined VERYBAD_NODE_EXE (
    if exist "%VERYBAD_NODE_LICENSE%" (
        echo Using Node.js from "%VERYBAD_NODE_EXE%".
    ) else (
        echo WARNING: Node.js license not found at "%VERYBAD_NODE_LICENSE%".
        echo Node.js will NOT be bundled: yt-dlp will fail on age-restricted videos.
        set "VERYBAD_NODE_EXE="
        set "VERYBAD_NODE_LICENSE="
    )
) else (
    echo WARNING: node.exe not found in PATH.
    echo Node.js will NOT be bundled: yt-dlp will fail on age-restricted videos.
)

:build
if not defined VERYBAD_BUILD_DIST_DIR set "VERYBAD_BUILD_DIST_DIR=dist"
if not defined VERYBAD_BUILD_WORK_DIR set "VERYBAD_BUILD_WORK_DIR=build\verybad_webview"

echo Building the Windows application...
"%PYTHON%" -m PyInstaller verybad_webview.spec --noconfirm --distpath "%VERYBAD_BUILD_DIST_DIR%" --workpath "%VERYBAD_BUILD_WORK_DIR%"
if errorlevel 1 goto :build_failed

echo.
set "BUNDLE=%VERYBAD_BUILD_DIST_DIR%\VeryBadYoutubeDownloader"
if not exist "%BUNDLE%\VeryBadYoutubeDownloader.exe" goto :build_failed
if not exist "%BUNDLE%\_internal\runtime\node.exe" echo WARNING: node.exe was not bundled.
echo Build complete: "%BUNDLE%\VeryBadYoutubeDownloader.exe"
if /i not "%~1"=="install" exit /b 0
set "INSTALL_DIR=C:\Install\VeryBadYoutubeDownloader"
set "APP_VERSION="
for /f "delims=" %%V in ('.venv\Scripts\python.exe -c "import version; print(version.__version__)"') do set "APP_VERSION=%%V"
if not defined APP_VERSION goto :build_failed
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0self_update.ps1" -LocalInstall -Staged "%BUNDLE%" -Install "%INSTALL_DIR%" -Version "%APP_VERSION%"
if errorlevel 1 exit /b 1
echo Installed version %APP_VERSION% at "%INSTALL_DIR%".
exit /b 0

:usage
echo Usage: build.bat [install]
exit /b 1

:missing_python
echo ERROR: Python environment .venv was not found.
echo Create it with: python -m venv .venv
echo Install dependencies with: .venv\Scripts\python.exe -m pip install -r requirements-build.txt
exit /b 1

:missing_ffmpeg
echo ERROR: Required FFmpeg files are missing:
echo   "%VERYBAD_FFMPEG_DIR%"
if /i "%VERYBAD_FFMPEG_MODE%"=="local" echo Expected ffmpeg.exe and FFmpeg-GPL-3.0.txt.
if /i "%VERYBAD_FFMPEG_MODE%"=="release" echo Expected ffmpeg.exe, ffprobe.exe, SHA256SUMS, source archives, and license files.
echo Set VERYBAD_FFMPEG_DIR to a prepared bundle directory.
exit /b 1

:build_failed
echo.
echo Build failed.
exit /b 1
