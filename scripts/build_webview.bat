@echo off
setlocal
rem Build the pywebview application (verybad_webview.spec) and optionally
rem update the installed copy at C:\Install\VeryBadYoutubeDownloader.
rem Usage: build_webview.bat [install]
cd /d "%~dp0.."

set "PYTHON=.venv\Scripts\python.exe"
if not exist "%PYTHON%" goto :missing_python

rem FFmpeg bundle detection mirrors build.bat (release bundle wins over local).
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

echo Building the pywebview application...
"%PYTHON%" -m PyInstaller verybad_webview.spec --noconfirm --distpath "%VERYBAD_BUILD_DIST_DIR%" --workpath "%VERYBAD_BUILD_WORK_DIR%"
if errorlevel 1 goto :build_failed

if not exist "%VERYBAD_BUILD_DIST_DIR%\VeryBadYoutubeDownloader\_internal\runtime\node.exe" (
    echo WARNING: node.exe is NOT bundled in _internal\runtime — yt-dlp will fail on age-restricted videos.
)

echo.
echo Build complete: "%VERYBAD_BUILD_DIST_DIR%\VeryBadYoutubeDownloader\VeryBadYoutubeDownloader.exe"

if /i not "%~1"=="install" (
    echo Tip: run "build_webview.bat install" to also update C:\Install\VeryBadYoutubeDownloader.
    exit /b 0
)

:install
set "INSTALL_DIR=C:\Install\VeryBadYoutubeDownloader"
rem tasklist возвращает errorlevel 0 даже без совпадений — ищем имя в выводе.
set "APP_RUNNING="
for /f "delims=" %%P in ('tasklist /FI "IMAGENAME eq VeryBadYoutubeDownloader.exe" 2^>nul ^| findstr /I "VeryBadYoutubeDownloader"') do set "APP_RUNNING=1"
if defined APP_RUNNING (
    echo ERROR: VeryBadYoutubeDownloader.exe is running. Close it and retry.
    exit /b 1
)
echo Updating installed copy at "%INSTALL_DIR%" (data\ and logs\ are preserved)...
robocopy "%VERYBAD_BUILD_DIST_DIR%\VeryBadYoutubeDownloader" "%INSTALL_DIR%" /E /NFL /NDL /NJH /NJS /NP
if errorlevel 8 goto :install_failed
for /f "usebackq delims=" %%V in (`findstr /B "## [" "%INSTALL_DIR%\_internal\CHANGELOG.md"`) do (
    echo Installed version: %%V
    goto :done
)
:done
exit /b 0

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

:install_failed
echo ERROR: robocopy failed with code %errorlevel%. The exe may be locked.
exit /b 1
