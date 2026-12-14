@echo off
rem Запуск VeryBad Youtube Downloader.
rem Скрипт лежит в scripts/, проект — на уровень выше.
cd /d "%~dp0.."

if exist .venv\Scripts\python.exe (
    ".venv\Scripts\python.exe" webview_app.py
) else (
    python webview_app.py
)

if errorlevel 1 (
    echo.
    echo Ошибка запуска. Убедитесь, что зависимости установлены:
    echo pip install -r requirements.txt
    pause
)
