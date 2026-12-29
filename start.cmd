@echo off
setlocal
cd /d "%~dp0"
rem PowerShell 7 passes its module path on, which hides Get-FileHash from powershell.exe.
set "PSModulePath="
if not exist .venv\Scripts\python.exe (
  py -3.13 -m venv .venv || goto fail
)
fc /b requirements.txt .venv\installed.txt >nul 2>&1
if errorlevel 1 (
  .venv\Scripts\python.exe -m pip install -r requirements.txt || goto fail
  copy /y requirements.txt .venv\installed.txt >nul
)
if not exist hand.task (
  curl.exe -fLsS https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task -o hand.task.tmp || goto fail
  move /y hand.task.tmp hand.task >nul
)
powershell.exe -NoProfile -Command "if ((Get-FileHash -LiteralPath hand.task).Hash -ne 'FBC2A30080C3C557093B5DDFC334698132EB341044CCEE322CCF8BCF3607CDE1') { exit 1 }" || goto fail
if not exist rtmdet_hand.onnx powershell.exe -NoProfile -ExecutionPolicy Bypass -File tools\fetch_detector.ps1
if /i "%~1"=="test" (
  .venv\Scripts\python.exe -m pytest -q
  exit /b
)
if exist frontend\package.json (
  .venv\Scripts\python.exe tools\build_editor.py || goto fail
)
rem HandMotionSetup.exe prepares everything with "setup" and starts nothing.
if /i "%~1"=="setup" exit /b 0
set "HANDMOTION_OPEN="
if /i not "%~1"=="server" (
  set "HANDMOTION_OPEN=1"
  set "UVICORN_PORT=8000"
)
.venv\Scripts\python.exe -m uvicorn src.api.server:app --host 127.0.0.1
set "CODE=%errorlevel%"
echo %date% %time% server exit code %CODE% >> .data\exit.log
if not "%CODE%"=="0" (echo Server stopped with an error. See the messages above. & pause)
exit /b
:fail
echo Setup failed. Check Python 3.13, Node.js and npm, network and hand.task.
if /i not "%~1"=="setup" pause
exit /b 1
