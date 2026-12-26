@echo off
rem GrabNova relay watchdog - keep the relay and its tunnel alive, forever.
rem Put ngrok.exe next to this file (or on PATH) and run this once.
title GrabNova Relay - DO NOT CLOSE
cd /d "%~dp0"
set "NGROK=%~dp0ngrok.exe"
if not exist "%NGROK%" set "NGROK=ngrok.exe"
set "DOMAIN=stable-pavement-sample.ngrok-free.dev"
if not exist "relay-node\server.mjs" (
  echo [x] relay-node\server.mjs missing - this file must sit next to the folders
  pause
  exit /b 1
)
:loop
netstat -an | find "0.0.0.0:8080" | find "LISTENING" >nul || start "relay" /min cmd /c "node relay-node\server.mjs >> relay.log 2>&1"
tasklist /fi "imagename eq ngrok.exe" /nh | find /i "ngrok.exe" >nul || start "ngrok" /min cmd /c ""%NGROK%" http --domain=%DOMAIN% 8080 >> ngrok.log 2>&1"
timeout /t 30 /nobreak >nul
goto loop
