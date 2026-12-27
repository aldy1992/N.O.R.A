@echo off
title N.O.R.A. // Neural Omniscient Robotic Assistant Server
color 0B
echo ===============================================================
echo    N.O.R.A. // NEURAL OMNISCIENT ROBOTIC ASSISTANT LAUNCHER
echo ===============================================================
echo.
cd /d "%~dp0"

set "PY_EXE=python"
if exist "C:\Python314\python.exe" (
    set "PY_EXE=C:\Python314\python.exe"
)

echo [1/4] Checking Local Ollama Neural Engine on port 11434...
netstat -aon | findstr :11434 | findstr LISTENING >nul 2>&1
if errorlevel 1 (
    if exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" (
        echo       Starting Ollama local AI server in background...
        start /min "" "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" serve
        timeout /t 2 /nobreak >nul
    )
)

echo [2/4] Cleaning up any previous HUD server on port 8080...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr :8080 ^| findstr LISTENING') do (
    taskkill /F /PID %%a >nul 2>&1
)

echo [3/4] Launching Full-Screen N.O.R.A. Executive HUD in 2 seconds...
start /b "" powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep -Seconds 2; try { Start-Process 'msedge.exe' -ArgumentList '--start-fullscreen','--app=http://127.0.0.1:8080','--autoplay-policy=no-user-gesture-required' -ErrorAction Stop } catch { Start-Process 'http://127.0.0.1:8080' }"

echo [4/4] Starting N.O.R.A. FastAPI ^& Deep Voice Server on port 8080 using %PY_EXE%...
"%PY_EXE%" -m uvicorn backend.main:app --host 127.0.0.1 --port 8080
pause
