@echo off
rem Arodam uninstaller launcher. Pure ASCII; no administrator rights needed.
rem Passes every argument through, e.g.:  uninstall.bat -DryRun   or   uninstall.bat -KeepConfig
rem Waits for a key at the end when interactive so errors stay readable. Never waits with
rem -DryRun, -NoPause, ARODAM_NO_PAUSE=1 or redirected input.
if not exist "%~dp0install.ps1" if not exist "%~dp0wheelhouse" if defined TEMP if exist "%TEMP%\" cd /d "%TEMP%"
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
if defined WAIT_KEY set "ARODAM_NO_PAUSE=1"
where powershell >nul 2>nul
if errorlevel 1 (
  echo [arodam] ERROR: Windows PowerShell was not found on this PC.
  set "RC=9009"
  goto finish_err
)
set "SELF_BAT=%~f0"
set "SCRIPT_DIR=%~dp0"
set "PS_SCRIPT=%SCRIPT_DIR%uninstall.ps1"
if not exist "%PS_SCRIPT%" (
  echo [arodam] ERROR: uninstall.ps1 was not found next to uninstall.bat.
  set "RC=2"
  goto finish_err
)
set "ARODAM_SELF_BAT=%SELF_BAT%"
powershell -NoProfile -ExecutionPolicy Bypass -File "%PS_SCRIPT%" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo [arodam] The uninstaller stopped with exit code %RC%.
  echo [arodam] If Arodam Launcher, Arodam Atlas, or an AI app is running, close it and run uninstall.bat again.
  echo [arodam] If Windows says the files came from the internet, unblock the extracted folder:
  echo [arodam]   powershell -NoProfile -Command "Get-ChildItem -LiteralPath '%SCRIPT_DIR%' -Recurse | Unblock-File"
  goto finish_err
)
if defined WAIT_KEY (
  set "TIMEOUT_EXE=%SystemRoot%\System32\timeout.exe"
  if exist "%SystemRoot%\System32\timeout.exe" (
    "%SystemRoot%\System32\timeout.exe" /t 0 >nul 2>nul
    if not errorlevel 1 (
      echo.
      echo Press any key to close this window . . .
      pause >nul
    )
  ) else (
    echo.
    echo Press any key to close this window . . .
    pause >nul
  )
)
if not exist "%PS_SCRIPT%" if not exist "%SCRIPT_DIR%install.ps1" if not exist "%SCRIPT_DIR%wheelhouse" (
  (goto) 2>nul & del /f /q "%SELF_BAT%" >nul 2>nul & rmdir "%SCRIPT_DIR%" >nul 2>nul & exit /b 0
)
endlocal & exit /b 0
:finish_err
if not defined WAIT_KEY goto end_err
set "TIMEOUT_EXE=%SystemRoot%\System32\timeout.exe"
if not exist "%TIMEOUT_EXE%" goto wait_err
"%TIMEOUT_EXE%" /t 0 >nul 2>nul
if errorlevel 1 goto end_err
:wait_err
echo.
echo Press any key to close this window . . .
pause >nul
:end_err
endlocal & exit /b %RC%
