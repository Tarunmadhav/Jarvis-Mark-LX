@echo off
rem One-click start. Installs what is missing the first time, then runs JARVIS.
setlocal
cd /d "%~dp0"
set "PIP_CACHE_DIR=%~dp0.cache\pip"
set "npm_config_cache=%~dp0.cache\npm"
set "electron_config_cache=%~dp0.cache\electron"

if not exist ".venv\Scripts\python.exe" (
  echo Creating the Python environment ...
  python -m venv .venv || goto :fail
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
)

rem Runs again only when the list of packages has changed, for example after an update.
fc /b requirements.txt ".venv\installed.txt" >nul 2>&1
if errorlevel 1 (
  echo Installing what JARVIS needs ...
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :fail
  nvidia-smi >nul 2>&1 && ".venv\Scripts\python.exe" -m pip install -r requirements-gpu.txt
  copy /y requirements.txt ".venv\installed.txt" >nul
)

if not exist "ui\dist\index.html" (
  echo Building the HUD ...
  pushd ui
  call npm install || goto :fail
  call npm run build || goto :fail
  if not exist "node_modules\electron\dist\electron.exe" node node_modules\electron\install.js
  popd
)

".venv\Scripts\python.exe" -m jarvis %*
if errorlevel 1 goto :fail
exit /b 0

:fail
echo.
echo JARVIS stopped with an error. See the messages above and "Troubleshooting" in README.md.
pause
exit /b 1
