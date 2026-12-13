@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Chua cai dat. Hay chay cai-dat.bat truoc.
  pause
  exit /b 1
)
echo Xuong Giay dang mo tai http://127.0.0.1:8765  (dong cua so nay de tat)
start "" http://127.0.0.1:8765
".venv\Scripts\python.exe" -m uvicorn server.app:app --host 127.0.0.1 --port 8765
