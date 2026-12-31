@echo off
rem Arodam installer launcher. Pure ASCII; no administrator rights needed.
rem Passes every argument through, e.g.:  install.bat -WithPdf   or   install.bat -DryRun
rem Waits for a key at the end so a double-clicked window stays readable. It never waits with
rem -DryRun, -NoPause, ARODAM_NO_PAUSE=1 or redirected input.
setlocal
set "WAIT_KEY=1"
if defined ARODAM_NO_PAUSE set "WAIT_KEY="
:scan_args
set "ARG=%~1"
if defined ARG goto check_arg
if [%1]==[] goto args_done
:check_arg
if /i "%ARG:~0,7%"=="-DryRun" set "WAIT_KEY="
if /i "%ARG:~0,8%"=="-NoPause" set "WAIT_KEY="
shift /1
goto scan_args
:args_done
rem This launcher does the waiting, so install.ps1 must not ask a second time.
if defined WAIT_KEY set "ARODAM_NO_PAUSE=1"
where powershell >nul 2>nul
if errorlevel 1 (
  echo [arodam] ERROR: Windows PowerShell was not found on this PC.
  set "RC=9009"
  goto finish
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo [arodam] The installer stopped with exit code %RC%.
  echo [arodam] If PowerShell scripts are blocked by Group Policy ^(ExecutionPolicy^), ask your IT
  echo [arodam] administrator, or install manually with Python 3.11+:
  echo [arodam]   py -3 -m venv "%%LOCALAPPDATA%%\arodam\venv"
  echo [arodam]   "%%LOCALAPPDATA%%\arodam\venv\Scripts\python.exe" -m pip install --no-index --find-links "%~dp0wheelhouse" arodam
  echo [arodam] If Windows says the files came from the internet, unblock the extracted folder:
  echo [arodam]   powershell -NoProfile -Command "Get-ChildItem -LiteralPath '%~dp0' -Recurse | Unblock-File"
)
:finish
if not defined WAIT_KEY goto end
rem timeout.exe fails at once when input is redirected (scripts, CI): do not wait there.
set "TIMEOUT_EXE=%SystemRoot%\System32\timeout.exe"
if not exist "%TIMEOUT_EXE%" goto wait_key
"%TIMEOUT_EXE%" /t 0 >nul 2>nul
if errorlevel 1 goto end
:wait_key
echo.
echo Press any key to close this window . . .
pause >nul
:end
endlocal & exit /b %RC%
