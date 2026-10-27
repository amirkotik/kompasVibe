@echo off
chcp 65001 >nul
title KOMPAS-3D MCP Server
cd /d "%~dp0"

echo ========================================================
echo   KOMPAS-3D Model Context Protocol (MCP) Server
echo   Режим: SSE (Server-Sent Events) :: Порт: 8000
echo ========================================================
echo.

where python >nul 2>nul
if %errorlevel% equ 0 (
    set "PY_CMD=python"
) else (
    where py >nul 2>nul
    if %errorlevel% equ 0 (
        set "PY_CMD=py -3"
    ) else (
        echo [ОШИБКА] Python не найден в PATH!
        echo Установите Python 3.11+ и добавьте его в системную переменную PATH.
        pause
        exit /b 1
    )
)

echo Запуск сервера через %PY_CMD%...
%PY_CMD% run_server.py --transport sse --port 8000 --host 0.0.0.0

if %errorlevel% neq 0 (
    echo.
    echo [ОШИБКА] Сервер завершился с кодом ошибки %errorlevel%.
    pause
)
