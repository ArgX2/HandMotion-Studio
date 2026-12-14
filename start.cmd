@echo off
setlocal
cd /d "%~dp0"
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
if /i "%~1"=="test" (
  .venv\Scripts\python.exe -m pytest -q
  exit /b
)
if exist frontend\package.json if not exist frontend\dist\index.html (
  pushd frontend
  if not exist node_modules call npm install --no-audit --no-fund || goto fail
  call npm run build || goto fail
  popd
)
set "HANDMOTION_OPEN="
if /i not "%~1"=="server" (
  set "HANDMOTION_OPEN=1"
  set "UVICORN_PORT=8000"
)
.venv\Scripts\python.exe -m uvicorn server:app --host 127.0.0.1
exit /b
:fail
echo Installation or checksum failed. Check Python 3.13, network and hand.task.
pause
exit /b 1
