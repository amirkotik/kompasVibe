@echo off
title KOMPAS-3D MCP Server
cd /d "%~dp0"

echo ========================================================
echo   KOMPAS-3D Model Context Protocol [MCP] Server
echo   Mode: SSE [Server-Sent Events] - Port: 8000
echo ========================================================
echo.

where python >nul 2>nul
if %errorlevel% equ 0 (
    set "PY_CMD=python"
    goto :RUN
)

where py >nul 2>nul
if %errorlevel% equ 0 (
    set "PY_CMD=py -3"
    goto :RUN
)

if exist "%LOCALAPPDATA%\Programs\Python\Python314-arm64\python.exe" (
    set "PY_CMD=%LOCALAPPDATA%\Programs\Python\Python314-arm64\python.exe"
    goto :RUN
)

if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
    set "PY_CMD=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    goto :RUN
)

if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" (
    set "PY_CMD=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
    goto :RUN
)

echo [ERROR] Python not found in PATH!
echo Please install Python 3.11+ and add it to PATH.
pause
exit /b 1

:RUN
echo Starting server using %PY_CMD%...
%PY_CMD% run_server.py --transport sse --port 8000 --host 0.0.0.0

if %errorlevel% neq 0 (
    echo.
    echo [ERROR] Server exited with code %errorlevel%.
    pause
)
