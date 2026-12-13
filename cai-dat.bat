@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [1/3] Tao moi truong Python...
if not exist ".venv\Scripts\python.exe" python -m venv .venv
echo [2/3] Cai thu vien (FastAPI, VieNeu-TTS, Playwright)...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
echo [3/3] Cai skill papercraft...
if not exist "vendor\papercraft" git clone --depth 1 https://github.com/xikhar/papercraft vendor\papercraft
if not exist ".claude\skills\papercraft" xcopy /E /I /Q vendor\papercraft\skills\papercraft .claude\skills\papercraft >nul
echo Xong. Chay start.bat de mo Xuong Giay.
pause
