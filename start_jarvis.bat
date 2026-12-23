@echo off
rem Double-click to start JARVIS. The first time it installs everything; after an update it installs what is new.
rem Then it hands over to jarvis.exe, which runs without a window like this one and sits next to the clock.
rem With words behind it (--setup, --no-voice, --no-ui) it runs here instead, with all messages visible.
setlocal
cd /d "%~dp0"
title Starting JARVIS
set "PIP_CACHE_DIR=%~dp0.cache\pip"
set "npm_config_cache=%~dp0.cache\npm"
set "electron_config_cache=%~dp0.cache\electron"
set "PY=%~dp0.venv\Scripts\python.exe"
set "NEWER=import glob, os, sys; made, *source = sys.argv[1:]; age = os.path.getmtime; sys.exit(not os.path.exists(made) or max(age(f) for s in source for f in glob.glob(s, recursive=True)) > age(made))"
set "WHAT="

if exist "%PY%" goto :packages
echo Setting up JARVIS. This takes a while the first time.
rem Drives other than C: let every account on this PC change files. This program starts by itself, so only you and Windows may change it.
"%SystemRoot%\System32\icacls.exe" "%~dp0." /inheritance:r /grant:r "%USERDOMAIN%\%USERNAME%:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" /q >nul
set "BASE="
for %%c in ("py -3.11" "py -3.12" "py -3.13" "python") do if not defined BASE (
  %%~c -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && set "BASE=%%~c"
)
set "WHAT=Python 3.11 is missing. Install it with:  winget install Python.Python.3.11   then double-click this file again."
if not defined BASE goto :fail
set "WHAT=I couldn't create the Python environment. Is this drive full?"
%BASE% -m venv .venv || goto :fail

:packages
rem Runs again only when the list of packages has changed, for example after an update.
fc /b requirements.txt ".venv\installed.txt" >nul 2>&1 && goto :screen
echo Installing what JARVIS needs ...
set "WHAT=I couldn't install the packages. Check your internet connection and free disk space, then try again."
"%PY%" -m pip install --disable-pip-version-check -r requirements.txt || goto :fail
"%SystemRoot%\System32\nvidia-smi.exe" >nul 2>&1 && "%PY%" -m pip install --disable-pip-version-check -r requirements-gpu.txt
copy /y requirements.txt ".venv\installed.txt" >nul

:screen
rem Built again when its source is newer.
"%PY%" -I -c "%NEWER%" ui/dist/index.html ui/src/** ui/index.html ui/package.json && goto :program
echo Building the screen ...
set "WHAT=Node is missing. Install it with:  winget install OpenJS.NodeJS.LTS   then double-click this file again."
where npm >nul 2>&1 || goto :fail
set "WHAT=I couldn't build the screen. Check your internet connection and free disk space, then try again."
pushd ui
call npm install --no-fund --no-audit || goto :fail
call npm run build || goto :fail
if not exist "node_modules\electron\dist\electron.exe" node node_modules\electron\install.js
popd

:program
if not "%~1"=="" goto :here
findstr /r /c:"\"setup_done\": *true" data\config.json >nul 2>&1 || "%PY%" -m jarvis --setup
rem jarvis.exe is made on this PC from scripts\launcher\jarvis.cs, with the compiler that comes with Windows.
"%PY%" -I -c "%NEWER%" jarvis.exe scripts/launcher/jarvis.cs && goto :go
set "NEW="
if not exist jarvis.exe set "NEW=1"
set "WHAT=I couldn't build jarvis.exe. The messages above say why. JARVIS still runs with:  start_jarvis.bat --no-ui"
"%SystemRoot%\Microsoft.NET\Framework64\v4.0.30319\csc.exe" -nologo -target:winexe -platform:x64 -optimize+ -r:System.Windows.Forms.dll -r:System.Drawing.dll ^
  -win32icon:scripts\launcher\jarvis.ico -win32manifest:scripts\launcher\app.manifest -out:jarvis.new.exe scripts\launcher\jarvis.cs || goto :fail
rem While JARVIS runs its program can't be replaced; the old one then stays until next time.
move /y jarvis.new.exe jarvis.exe >nul 2>&1 || del jarvis.new.exe
if defined NEW "%~dp0jarvis.exe" --autostart

:go
start "" "%~dp0jarvis.exe"
exit /b 0

:here
"%PY%" -m jarvis %*
if errorlevel 3 (echo JARVIS is already running: look for its icon next to the clock.& pause& exit /b 3)
if errorlevel 1 (set "WHAT=JARVIS stopped with an error. The messages above say why."& goto :fail)
exit /b 0

:fail
echo.
echo %WHAT%
echo There is more help in README.md, under "If something is wrong".
pause
exit /b 1
