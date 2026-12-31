# Arodam uninstaller for Windows (no administrator rights required).
#
# Works with Windows PowerShell 5.1 and PowerShell 7+. This file is pure ASCII on purpose.
#
# What it does:
#   1. Runs "arodam disconnect all" (removes only Arodam's own entries from Claude Code,
#      Claude Desktop, Antigravity and Codex settings; current environment variables are passed through).
#   2. Removes the three Start Menu shortcuts, User PATH entry and per-user Windows Apps uninstall entry.
#   3. Stops any running Arodam processes inside the install folder, then removes the venv (or uv tool).
#   4. Unless -KeepConfig: deletes the rebuildable local cache and sets aside profiles.json
#      (renamed, never deleted) if the installer created it, then cleans up installed uninstaller copies
#      and removes the parent arodam folder only if completely empty.
#
# It NEVER deletes your cloud KNOWLEDGE folder, your doc_roots or any source document.

[CmdletBinding()]
param(
    [string]$InstallDir = "",
    [string]$StartMenuDir = "",
    [switch]$KeepConfig,
    [switch]$DryRun,
    [switch]$PauseOnExit,
    [switch]$NoPause,
    [string]$PathEnvFile = "",
    [string]$UninstallRegFile = ""
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2.0

$InfoName = "arodam-install.json"
$ShortcutNames = @("Arodam Launcher.lnk", "Arodam Atlas.lnk", "Arodam Doctor.lnk")

function Write-Step([string]$msg) { Write-Host "[arodam] $msg" }
function Write-Warn([string]$msg) { Write-Host "[arodam] WARNING: $msg" }
function Write-Plan([string]$msg) { Write-Host "[arodam] (dry-run) $msg" }
function Wait-IfPaused {
    if (-not $PauseOnExit -or $NoPause -or $DryRun -or $env:ARODAM_NO_PAUSE) { return }
    try {
        if (-not [Environment]::UserInteractive) { return }
        if ([Console]::IsInputRedirected -or [Console]::IsOutputRedirected) { return }
        Write-Host ""
        [void](Read-Host "Press Enter to close")
    } catch {}
}
function Stop-Uninstall([string]$msg, [int]$code = 1) {
    Write-Host "[arodam] ERROR: $msg"
    Wait-IfPaused
    exit $code
}

if (-not $InstallDir) {
    if (-not $env:LOCALAPPDATA) { Stop-Uninstall "LOCALAPPDATA is not set; pass -InstallDir." 2 }
    $InstallDir = Join-Path (Join-Path $env:LOCALAPPDATA "arodam") "venv"
}
if (-not $StartMenuDir) {
    if (-not $env:APPDATA) { Stop-Uninstall "APPDATA is not set; pass -StartMenuDir." 2 }
    $StartMenuDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Arodam"
}
$InstallDir = [System.IO.Path]::GetFullPath($InstallDir)
$StartMenuDir = [System.IO.Path]::GetFullPath($StartMenuDir)

Write-Step "Arodam uninstaller"
Write-Step "Install dir : $InstallDir"
Write-Step "Start Menu  : $StartMenuDir"
if ($DryRun) { Write-Step "Dry run: nothing will be changed." }

# ---------------------------------------------------------------------------
# Read the install record
# ---------------------------------------------------------------------------
$info = $null
$infoPath = Join-Path $InstallDir $InfoName
if (Test-Path -LiteralPath $infoPath) {
    try {
        $raw = [System.IO.File]::ReadAllText($infoPath, (New-Object System.Text.UTF8Encoding($false)))
        $info = $raw | ConvertFrom-Json
    } catch {
        Write-Warn "Could not read $infoPath; continuing with defaults."
    }
}
$method = "venv"
$arodamExe = Join-Path $InstallDir "Scripts\arodam.exe"
$profilesExistedBefore = $true   # unknown -> assume the user had it and keep it
$pathAdded = $false
$pathEntry = ""
$uninstallerDir = ""
$uninstallRegKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Arodam"
if ($null -ne $info) {
    if ($info.method) { $method = [string]$info.method }
    if ($info.arodam_exe) { $arodamExe = [string]$info.arodam_exe }
    if ($null -ne $info.profiles_existed_before) { $profilesExistedBefore = [bool]$info.profiles_existed_before }
    if ($info.PSObject.Properties['path_added']) { $pathAdded = [bool]$info.path_added }
    if ($info.PSObject.Properties['path_entry'] -and $info.path_entry) { $pathEntry = [string]$info.path_entry }
    if ($info.PSObject.Properties['uninstaller_dir'] -and $info.uninstaller_dir) { $uninstallerDir = [string]$info.uninstaller_dir }
    if ($info.PSObject.Properties['uninstall_reg_key'] -and $info.uninstall_reg_key) { $uninstallRegKey = [string]$info.uninstall_reg_key }
}
Write-Step "Method      : $method"

# Safety: only folders that carry our marker (install record or venv) are ever removed.
$isOurs = (Test-Path -LiteralPath $infoPath) -or (Test-Path -LiteralPath (Join-Path $InstallDir "pyvenv.cfg"))
$root = [System.IO.Path]::GetPathRoot($InstallDir)
if ($InstallDir.TrimEnd('\') -eq $root.TrimEnd('\')) { Stop-Uninstall "-InstallDir must not be a drive root." 2 }
if ($env:USERPROFILE -and ($InstallDir.TrimEnd('\') -ieq ([System.IO.Path]::GetFullPath($env:USERPROFILE)).TrimEnd('\'))) {
    Stop-Uninstall "-InstallDir must not be your user folder." 2
}
if (Test-Path -LiteralPath $InstallDir) {
    foreach ($guard in @("KNOWLEDGE", "arodam.manifest.json")) {
        if (Test-Path -LiteralPath (Join-Path $InstallDir $guard)) {
            Stop-Uninstall "$InstallDir contains '$guard' (user data); refusing to remove it." 2
        }
    }
}

# ---------------------------------------------------------------------------
# 1. Disconnect AI clients
# ---------------------------------------------------------------------------
if (Test-Path -LiteralPath $arodamExe) {
    if ($DryRun) {
        Write-Plan "would run: `"$arodamExe`" disconnect all"
    } else {
        Write-Step "Disconnecting AI clients (arodam disconnect all) ..."
        $discRc = 0
        try {
            & $arodamExe disconnect all
            $discRc = $LASTEXITCODE
        } catch {
            Write-Warn "Could not launch $arodamExe ($($_.Exception.Message))."
            $discRc = 1
        }
        if ($discRc -ne 0) {
            $exeWorks = $false
            try {
                & $arodamExe --version 2>$null | Out-Null
                if ($LASTEXITCODE -eq 0) { $exeWorks = $true }
            } catch { $exeWorks = $false }
            if (-not $exeWorks) {
                Write-Warn "The installed Python environment appears broken (base Python may have moved or been removed), so automatic disconnect could not run."
                Write-Warn "Install Python 3.11+ from https://www.python.org/downloads/windows/, run install.bat to repair the venv, then run uninstall.bat again."
            } else {
                Write-Warn "disconnect all exited with $discRc. Check the output above to see which AI clients were already disconnected and which one stopped."
                Write-Warn "Fix the reported file and run this uninstaller again, or disconnect one client at a time: arodam disconnect <client>."
            }
            Wait-IfPaused
            exit 4
        }
    }
} else {
    Write-Warn "arodam.exe not found ($arodamExe); skipping disconnect."
}

# ---------------------------------------------------------------------------
# 2. Start Menu shortcuts (only ours)
# ---------------------------------------------------------------------------
foreach ($n in $ShortcutNames) {
    $lnk = Join-Path $StartMenuDir $n
    if (Test-Path -LiteralPath $lnk) {
        if ($DryRun) { Write-Plan "would remove $lnk" }
        else { Remove-Item -LiteralPath $lnk -Force; Write-Step "Removed $lnk" }
    }
}
if ((Test-Path -LiteralPath $StartMenuDir) -and -not $DryRun) {
    if (-not (Get-ChildItem -LiteralPath $StartMenuDir -Force | Select-Object -First 1)) {
        Remove-Item -LiteralPath $StartMenuDir -Force
    }
}

# Remove only the exact PATH entry added by install.ps1
if ($pathAdded -and $pathEntry) {
    $useFile = [bool]$PathEnvFile
    $allowHkcu = (-not $useFile) -and (-not $env:ARODAM_HOME)
    if ($useFile -or $allowHkcu) {
        if ($DryRun) {
            Write-Plan "would remove PATH entry: $pathEntry"
        } else {
            $curPath = ""
            if ($useFile) {
                if (Test-Path -LiteralPath $PathEnvFile) {
                    $curPath = [System.IO.File]::ReadAllText($PathEnvFile, (New-Object System.Text.UTF8Encoding($false))).Trim()
                }
            } else {
                $curPath = [Environment]::GetEnvironmentVariable("Path", "User")
                if ($null -eq $curPath) { $curPath = "" }
            }
            $normTarget = $pathEntry.TrimEnd('\').ToLowerInvariant()
            $kept = @($curPath -split ';' | Where-Object {
                $_ -and $_.Trim() -and ($_.Trim().TrimEnd('\').ToLowerInvariant() -ne $normTarget)
            })
            $newPath = ($kept -join ';')
            if ($useFile) {
                $enc = New-Object System.Text.UTF8Encoding($false)
                [System.IO.File]::WriteAllText($PathEnvFile, ($newPath + "`n"), $enc)
            } else {
                [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
            }
            Write-Step "Removed User PATH entry: $pathEntry"
        }
    }
}

# Remove per-user Windows Settings > Apps entry (HKCU)
$useRegFile = [bool]$UninstallRegFile
$allowRegHkcu = (-not $useRegFile) -and (-not $env:ARODAM_HOME)
if ($useRegFile) {
    if (Test-Path -LiteralPath $UninstallRegFile) {
        if ($DryRun) { Write-Plan "would remove uninstall registry record $UninstallRegFile" }
        else { Remove-Item -LiteralPath $UninstallRegFile -Force; Write-Step "Removed uninstall registry record $UninstallRegFile" }
    }
} elseif ($allowRegHkcu -and $uninstallRegKey -and (Test-Path -LiteralPath $uninstallRegKey)) {
    $isOurReg = $false
    try {
        $regProps = Get-ItemProperty -LiteralPath $uninstallRegKey -ErrorAction Stop
        if ($regProps.PSObject.Properties['Publisher'] -and ([string]$regProps.Publisher -in @("BUCHO", "BC"))) { $isOurReg = $true }
    } catch {
        $isOurReg = $false
    }
    if ($isOurReg) {
        if ($DryRun) { Write-Plan "would remove Windows Apps uninstall entry $uninstallRegKey" }
        else {
            try {
                Remove-Item -LiteralPath $uninstallRegKey -Recurse -Force
                Write-Step "Removed Windows Settings > Apps entry ($uninstallRegKey)"
            } catch {
                Write-Warn "Could not remove registry key ${uninstallRegKey}: $($_.Exception.Message)"
            }
        }
    }
}

# ---------------------------------------------------------------------------
# 3. Program files
# ---------------------------------------------------------------------------
if ($method -like "uv*") {
    $uv = Get-Command "uv" -ErrorAction SilentlyContinue
    if ($uv) {
        if ($DryRun) { Write-Plan "would run: uv tool uninstall arodam" }
        else {
            & $uv.Source tool uninstall arodam
            if ($LASTEXITCODE -ne 0) { Write-Warn "uv tool uninstall arodam exited with $LASTEXITCODE." }
        }
    } else {
        Write-Warn "uv not found; remove the tool later with: uv tool uninstall arodam"
    }
}
if (Test-Path -LiteralPath $InstallDir) {
    if (-not $isOurs) {
        Write-Warn "$InstallDir has no Arodam install marker; leaving it untouched."
    } else {
        # Stop only processes whose executable lives inside OUR $InstallDir (e.g. Launcher / Atlas / MCP)
        $prefix = $InstallDir.TrimEnd('\') + '\'
        $stoppedAny = $false
        $procs = @(Get-Process -ErrorAction SilentlyContinue)
        foreach ($p in $procs) {
            if ($p.Id -eq $PID) { continue }
            $ep = $null
            try { $ep = $p.Path } catch { $ep = $null }
            if ($ep -and $ep.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
                if ($DryRun) {
                    Write-Plan "would stop running Arodam process (PID $($p.Id)): $ep"
                } else {
                    Write-Step "Stopping running Arodam process (PID $($p.Id))..."
                    try { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue; $stoppedAny = $true } catch {}
                }
            }
        }
        if ($stoppedAny) { Start-Sleep -Milliseconds 400 }

        if ($DryRun) {
            Write-Plan "would remove $InstallDir"
        } else {
            try {
                Remove-Item -LiteralPath $InstallDir -Recurse -Force
                Write-Step "Removed $InstallDir"
            } catch {
                Stop-Uninstall ("Could not remove $InstallDir because a file is in use. " +
                    "Close Arodam Launcher, Arodam Atlas, Claude Desktop, Claude Code, and Antigravity, " +
                    "then run uninstall again. Details: $($_.Exception.Message)") 5
            }
        }
    }
}

# ---------------------------------------------------------------------------
# 4. Local cache and profile (local machine only; never the cloud folder)
# ---------------------------------------------------------------------------
function Stop-AtlasAppBrowsers([string]$appDir) {
    if (-not $appDir -or -not (Test-Path -LiteralPath $appDir)) { return }
    $fullApp = [System.IO.Path]::GetFullPath($appDir).TrimEnd('\')
    $stoppedB = 0
    try {
        $bProcs = @(Get-CimInstance Win32_Process -ErrorAction Stop | Where-Object {
            $_.ProcessId -ne $PID -and $_.CommandLine -and
            ($_.Name -match '^(msedge|msedgewebview2|chrome|chromium)(\.exe)?$') -and
            ($_.CommandLine.IndexOf($fullApp, [System.StringComparison]::OrdinalIgnoreCase) -ge 0)
        })
        foreach ($bp in $bProcs) {
            try { Stop-Process -Id ([int]$bp.ProcessId) -Force -ErrorAction SilentlyContinue; $stoppedB++ } catch {}
        }
    } catch {}
    if ($stoppedB -gt 0) { Start-Sleep -Milliseconds 500 }
}

if ($env:ARODAM_HOME) {
    $stateHome = $env:ARODAM_HOME
    $cacheRoot = Join-Path $env:ARODAM_HOME "cache"
} else {
    $stateHome = Join-Path $env:USERPROFILE ".arodam"
    if ($env:LOCALAPPDATA) { $cacheRoot = Join-Path $env:LOCALAPPDATA "arodam\cache" }
    else { $cacheRoot = Join-Path $stateHome "cache" }
}
if ($KeepConfig) {
    Write-Step "-KeepConfig: local cache and profiles kept ($stateHome)."
} else {
    $runtimeCands = @(
        $cacheRoot,
        (Join-Path $stateHome "atlas_app"),
        (Join-Path $stateHome "logs")
    )
    if ($env:LOCALAPPDATA) {
        $ladBase = Join-Path $env:LOCALAPPDATA "arodam"
        $runtimeCands += @(
            (Join-Path $ladBase "cache"),
            (Join-Path $ladBase "atlas_app"),
            (Join-Path $ladBase "logs")
        )
    }
    $seenDirs = @{}
    foreach ($rtDir in $runtimeCands) {
        if (-not $rtDir) { continue }
        $rtFull = [System.IO.Path]::GetFullPath($rtDir)
        $rtKey = $rtFull.TrimEnd('\').ToLowerInvariant()
        if ($seenDirs.ContainsKey($rtKey)) { continue }
        $seenDirs[$rtKey] = $true
        if (-not (Test-Path -LiteralPath $rtFull)) { continue }
        if ((Test-Path -LiteralPath (Join-Path $rtFull "arodam.manifest.json")) -or
            (Test-Path -LiteralPath (Join-Path $rtFull "KNOWLEDGE"))) {
            Write-Warn "$rtFull looks like a brain folder; leaving it untouched."
            continue
        }
        if ($DryRun) {
            Write-Plan "would remove local runtime folder $rtFull"
        } else {
            if ((Split-Path -Leaf $rtFull) -ieq "atlas_app") {
                Stop-AtlasAppBrowsers $rtFull
            }
            try {
                Remove-Item -LiteralPath $rtFull -Recurse -Force -ErrorAction Stop
                Write-Step "Removed local runtime folder $rtFull"
            } catch {
                Start-Sleep -Milliseconds 400
                try {
                    Remove-Item -LiteralPath $rtFull -Recurse -Force -ErrorAction Stop
                    Write-Step "Removed local runtime folder $rtFull"
                } catch {
                    Write-Warn "Could not completely remove ${rtFull}: $($_.Exception.Message)"
                }
            }
        }
    }
    if (Test-Path -LiteralPath $stateHome) {
        foreach ($rtFile in @("launcher.lock", "launcher.raise", "gui_prefs.json", "connect_state.json")) {
            $fp = Join-Path $stateHome $rtFile
            if (Test-Path -LiteralPath $fp) {
                if ($DryRun) { Write-Plan "would remove $fp" }
                else {
                    try { Remove-Item -LiteralPath $fp -Force -ErrorAction Stop } catch {}
                }
            }
        }
        foreach ($rcFile in @(Get-ChildItem -LiteralPath $stateHome -Filter "rules_cache*.json" -File -ErrorAction SilentlyContinue)) {
            if ($DryRun) { Write-Plan "would remove $($rcFile.FullName)" }
            else {
                try { Remove-Item -LiteralPath $rcFile.FullName -Force -ErrorAction Stop } catch {}
            }
        }
    }
    $prof = Join-Path $stateHome "profiles.json"
    if (Test-Path -LiteralPath $prof) {
        if ($profilesExistedBefore) {
            Write-Step "Kept $prof (it existed before Arodam was installed)."
        } else {
            $stamp = (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssZ")
            $aside = "$prof.uninstalled-$stamp"
            if ($DryRun) { Write-Plan "would rename $prof -> $aside" }
            else { Move-Item -LiteralPath $prof -Destination $aside; Write-Step "Profile set aside: $aside" }
        }
    }
    Write-Step "Connector backups are kept in $(Join-Path $stateHome 'backups')."
}

# ---------------------------------------------------------------------------
# 5. Installed uninstaller copies & empty %LOCALAPPDATA%\arodam folder
# ---------------------------------------------------------------------------
$installParent = Split-Path -Parent $InstallDir
$parentLeaf = Split-Path -Leaf $installParent
$safeParent = ($parentLeaf -and ($parentLeaf -ieq "arodam") -and
    ($installParent.TrimEnd('\') -ne $root.TrimEnd('\')) -and
    (-not $env:USERPROFILE -or ($installParent.TrimEnd('\') -ine ([System.IO.Path]::GetFullPath($env:USERPROFILE)).TrimEnd('\'))) -and
    (-not (Test-Path -LiteralPath (Join-Path $installParent "KNOWLEDGE"))) -and
    (-not (Test-Path -LiteralPath (Join-Path $installParent "arodam.manifest.json"))) -and
    (-not (Test-Path -LiteralPath (Join-Path $installParent "install.ps1"))) -and
    (-not (Test-Path -LiteralPath (Join-Path $installParent "wheelhouse"))))

$cleanUninstDir = $uninstallerDir
if (-not $cleanUninstDir -and $safeParent) { $cleanUninstDir = $installParent }
if ($cleanUninstDir -and (Test-Path -LiteralPath $cleanUninstDir)) {
    # Never delete files from an extracted release ZIP folder (which contains install.ps1 or wheelhouse)
    $looksLikeZip = (Test-Path -LiteralPath (Join-Path $cleanUninstDir "install.ps1")) -or
                    (Test-Path -LiteralPath (Join-Path $cleanUninstDir "wheelhouse"))
    $looksLikeUserData = (Test-Path -LiteralPath (Join-Path $cleanUninstDir "KNOWLEDGE")) -or
                         (Test-Path -LiteralPath (Join-Path $cleanUninstDir "arodam.manifest.json"))
    if (-not $looksLikeZip -and -not $looksLikeUserData) {
        $selfBat = ""
        if ($env:ARODAM_SELF_BAT) {
            try { $selfBat = [System.IO.Path]::GetFullPath($env:ARODAM_SELF_BAT) } catch { $selfBat = $env:ARODAM_SELF_BAT }
        }
        foreach ($uName in @("uninstall.ps1", "uninstall.bat")) {
            $uFile = Join-Path $cleanUninstDir $uName
            if (Test-Path -LiteralPath $uFile) {
                $uFull = [System.IO.Path]::GetFullPath($uFile)
                if ($selfBat -and ($uFull -ieq $selfBat)) {
                    # Caller uninstall.bat will remove itself and the empty parent directory cleanly on exit 0.
                    continue
                }
                if ($DryRun) { Write-Plan "would remove installed uninstaller $uFile" }
                else {
                    try { Remove-Item -LiteralPath $uFile -Force; Write-Step "Removed $uFile" }
                    catch { Write-Warn "Could not remove ${uFile}: $($_.Exception.Message)" }
                }
            }
        }
    }
}
if ($safeParent -and (Test-Path -LiteralPath $installParent)) {
    if ($DryRun) {
        Write-Plan "would remove $installParent if empty"
    } else {
        $curLoc = (Get-Location).Path
        if ($curLoc -and ($curLoc.TrimEnd('\') -ieq $installParent.TrimEnd('\'))) {
            if ($env:TEMP -and (Test-Path -LiteralPath $env:TEMP)) { Set-Location -LiteralPath $env:TEMP }
            elseif ($env:SystemRoot -and (Test-Path -LiteralPath $env:SystemRoot)) { Set-Location -LiteralPath $env:SystemRoot }
        }
        if (-not (Get-ChildItem -LiteralPath $installParent -Force | Select-Object -First 1)) {
            try { Remove-Item -LiteralPath $installParent -Force; Write-Step "Removed empty folder $installParent" }
            catch {}
        }
    }
}

Write-Host ""
Write-Step "Uninstall finished. Your cloud KNOWLEDGE folder and documents were not touched."
Wait-IfPaused
exit 0
