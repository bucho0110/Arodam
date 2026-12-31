# Arodam installer for Windows (no administrator rights required).
#
# Works with Windows PowerShell 5.1 and PowerShell 7+. This file is pure ASCII on purpose.
#
# Install order:
#   1. Offline: a wheelhouse folder (-Wheelhouse, or "wheelhouse" next to this script) that holds
#      arodam-*.whl -> pip install --no-index --find-links (no network at all). Falls back to
#      "uv tool install --no-index" only when no Python 3.11+ is found but uv is on PATH.
#   2. uv already on PATH -> UV_NATIVE_TLS=1, uv tool install arodam
#   3. Python 3.11+ -> venv in -InstallDir, then pip install arodam (HTTPS_PROXY is respected)
#
# uv is never downloaded unless -InstallUv is given. Shortcuts go to the Start Menu only;
# the Desktop (local or OneDrive) is never touched.
#
# -PauseOnExit waits for Enter before closing (success and errors). It never waits with -NoPause, -DryRun,
# a non-empty ARODAM_NO_PAUSE, or a redirected console. install.bat does its own waiting.

[CmdletBinding()]
param(
    [string]$Wheelhouse = "",
    [string]$InstallDir = "",
    [string]$StartMenuDir = "",
    [switch]$WithPdf,
    [switch]$NoPdf,
    [switch]$InstallUv,
    [switch]$DryRun,
    [switch]$NoShortcuts,
    [switch]$NoPath,
    [switch]$PauseOnExit,
    [switch]$NoPause,
    [string]$PathEnvFile = "",
    [string]$UninstallRegFile = "",
    [string]$PythonExe = "",
    [string]$Package = "arodam"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2.0

$InfoName = "arodam-install.json"
$MinMajor = 3
$MinMinor = 11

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

function Stop-Install([string]$msg, [int]$code = 1) {
    Write-Host "[arodam] ERROR: $msg"
    Wait-IfPaused
    exit $code
}

# Unexpected errors (network, disk, permissions) must stay readable with -PauseOnExit too.
trap {
    Write-Host "[arodam] ERROR: $($_.Exception.Message)"
    if ($_.InvocationInfo) { Write-Host $_.InvocationInfo.PositionMessage }
    Wait-IfPaused
    exit 1
}

function Write-Utf8NoBom([string]$path, [string]$text) {
    $enc = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($path, $text, $enc)
}

function Get-JsonProp($obj, [string]$name, $default) {
    if ($null -eq $obj) { return $default }
    $prop = $obj.PSObject.Properties[$name]
    if ($null -eq $prop) { return $default }
    return $prop.Value
}

function Stop-VenvProcesses([string]$dir) {
    $prefix = $dir.TrimEnd('\') + '\'
    $stopped = 0
    $procs = @()
    try {
        $procs = @(Get-CimInstance Win32_Process -ErrorAction Stop | Where-Object {
            $_.ExecutablePath -and ($_.ProcessId -ne $PID) -and
            $_.ExecutablePath.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)
        })
    } catch {
        try {
            $procs = @(Get-Process -ErrorAction SilentlyContinue | Where-Object {
                $_.Id -ne $PID -and $_.Path -and
                $_.Path.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)
            })
        } catch { $procs = @() }
    }
    foreach ($pr in $procs) {
        $procId = Get-JsonProp $pr "ProcessId" (Get-JsonProp $pr "Id" 0)
        if ($procId -and ($procId -ne $PID)) {
            try {
                Stop-Process -Id ([int]$procId) -Force -ErrorAction SilentlyContinue
                $stopped++
            } catch {}
        }
    }
    if ($stopped -gt 0) { Start-Sleep -Milliseconds 800 }
    return $stopped
}

function Stop-VenvGuiProcesses([string]$dir) {
    $prefix = $dir.TrimEnd('\') + '\'
    $stopped = 0
    $procs = @()
    try {
        $procs = @(Get-Process -ErrorAction SilentlyContinue | Where-Object {
            $_.Id -ne $PID -and $_.Path -and
            $_.Path.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase) -and
            ($_.ProcessName -match '^(pythonw|arodam-gui)$')
        })
    } catch { $procs = @() }
    foreach ($pr in $procs) {
        try {
            Stop-Process -Id ([int]$pr.Id) -Force -ErrorAction SilentlyContinue
            $stopped++
        } catch {}
    }
    if ($stopped -gt 0) { Start-Sleep -Milliseconds 500 }
    return $stopped
}

if ($WithPdf -and $NoPdf) { Stop-Install "Cannot specify both -WithPdf and -NoPdf." 2 }

function ConvertTo-JsonString([string]$s) {
    if ($null -eq $s) { return "null" }
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.Append('"')
    foreach ($ch in $s.ToCharArray()) {
        $code = [int]$ch
        if ($ch -eq '"') { [void]$sb.Append('\"') }
        elseif ($ch -eq '\') { [void]$sb.Append('\\') }
        elseif ($code -lt 32 -or $code -gt 126) { [void]$sb.Append(('\u{0:x4}' -f $code)) }
        else { [void]$sb.Append($ch) }
    }
    [void]$sb.Append('"')
    return $sb.ToString()
}

# ---------------------------------------------------------------------------
# Defaults (always derived from environment variables, so tests can isolate them)
# ---------------------------------------------------------------------------
if (-not $InstallDir) {
    if (-not $env:LOCALAPPDATA) { Stop-Install "LOCALAPPDATA is not set; pass -InstallDir." 2 }
    $InstallDir = Join-Path (Join-Path $env:LOCALAPPDATA "arodam") "venv"
}
if (-not $StartMenuDir) {
    if (-not $env:APPDATA) { Stop-Install "APPDATA is not set; pass -StartMenuDir." 2 }
    $StartMenuDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Arodam"
}
$InstallDir = [System.IO.Path]::GetFullPath($InstallDir)
$StartMenuDir = [System.IO.Path]::GetFullPath($StartMenuDir)
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Step "Arodam installer"
Write-Step "Install dir : $InstallDir"
if ($NoShortcuts) { Write-Step "Shortcuts   : disabled (-NoShortcuts)" }
else { Write-Step "Start Menu  : $StartMenuDir" }
if ($DryRun) { Write-Step "Dry run: nothing will be changed." }

# Refuse obviously dangerous install locations.
$homeDir = $env:USERPROFILE
$rootOfDir = [System.IO.Path]::GetPathRoot($InstallDir)
if ($InstallDir.TrimEnd('\') -eq $rootOfDir.TrimEnd('\')) { Stop-Install "-InstallDir must not be a drive root." 2 }
if ($homeDir -and ($InstallDir.TrimEnd('\') -ieq ([System.IO.Path]::GetFullPath($homeDir)).TrimEnd('\'))) {
    Stop-Install "-InstallDir must not be your user folder." 2
}
if ((Test-Path -LiteralPath $InstallDir) -and
    -not (Test-Path -LiteralPath (Join-Path $InstallDir "pyvenv.cfg")) -and
    -not (Test-Path -LiteralPath (Join-Path $InstallDir $InfoName)) -and
    (Get-ChildItem -LiteralPath $InstallDir -Force | Select-Object -First 1)) {
    Stop-Install "-InstallDir exists, is not empty and is not an Arodam install: $InstallDir" 2
}

# ---------------------------------------------------------------------------
# Mark-of-the-Web (files extracted from a downloaded zip)
# ---------------------------------------------------------------------------
function Test-Motw([string]$path) {
    try {
        $s = Get-Item -LiteralPath $path -Stream "Zone.Identifier" -ErrorAction Stop
        return ($null -ne $s)
    } catch {
        return $false
    }
}

$motw = @()
foreach ($f in @($MyInvocation.MyCommand.Path, (Join-Path $ScriptDir "uninstall.ps1"), (Join-Path $ScriptDir "uninstall.bat"))) {
    if ((Test-Path -LiteralPath $f) -and (Test-Motw $f)) { $motw += $f }
}
if ($motw.Count -gt 0) {
    Write-Warn "These files are marked as downloaded from the internet (Zone.Identifier):"
    foreach ($m in $motw) { Write-Host "           $m" }
    Write-Host "         If Windows blocks them, unblock the extracted folder once in PowerShell:"
    Write-Host "           Get-ChildItem -LiteralPath '$ScriptDir' -Recurse | Unblock-File"
    Write-Host "         (or right-click the zip > Properties > Unblock, then extract again)."
}

# ExecutionPolicy locked by Group Policy: tell the user what to do.
try {
    $gpo = @(Get-ExecutionPolicy -List | Where-Object {
        ($_.Scope -eq "MachinePolicy" -or $_.Scope -eq "UserPolicy") -and $_.ExecutionPolicy -ne "Undefined"
    })
    if ($gpo.Count -gt 0) {
        Write-Warn "PowerShell ExecutionPolicy is set by Group Policy ($($gpo[0].ExecutionPolicy))."
        Write-Host "         If this script is blocked, ask your IT administrator, or install without scripts:"
        Write-Host "           py -3 -m venv `"%LOCALAPPDATA%\arodam\venv`""
        Write-Host "           `"%LOCALAPPDATA%\arodam\venv\Scripts\python.exe`" -m pip install --no-index --find-links wheelhouse arodam"
    }
} catch {
    # Get-ExecutionPolicy is informational only here.
}

# ---------------------------------------------------------------------------
# Wheelhouse, Python and uv discovery
# ---------------------------------------------------------------------------
if (-not $Wheelhouse) {
    $cand = Join-Path $ScriptDir "wheelhouse"
    if (Test-Path -LiteralPath $cand) { $Wheelhouse = $cand }
}
function Get-ArodamWheelSortKey([string]$name) {
    if ($name -match '^arodam-(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?-') {
        $maj = [int]$Matches[1]; $min = [int]$Matches[2]; $pat = [int]$Matches[3]
        $preMap = @{ 'a' = 0; 'b' = 1; 'rc' = 2 }
        if ($Matches[4]) {
            $rank = $preMap[$Matches[4]]
            $pnum = [int]$Matches[5]
        } else {
            $rank = 3
            $pnum = 0
        }
        return ('{0:D6}.{1:D6}.{2:D6}.{3}.{4:D6}' -f $maj, $min, $pat, $rank, $pnum)
    }
    return ('000000.000000.000000.0.000000.' + $name)
}

$InfoPath = Join-Path $InstallDir $InfoName
$prevInfo = $null
if (Test-Path -LiteralPath $InfoPath) {
    try {
        $rawPrev = [System.IO.File]::ReadAllText($InfoPath, (New-Object System.Text.UTF8Encoding($false)))
        if ($rawPrev -and $rawPrev.Trim()) {
            $prevInfo = $rawPrev | ConvertFrom-Json
        }
    } catch {
        $prevInfo = $null
        Write-Warn "Existing $InfoName could not be parsed; starting a fresh install record."
    }
}
$isUpgrade = ($null -ne $prevInfo) -or (Test-Path -LiteralPath (Join-Path $InstallDir "pyvenv.cfg"))

if ((-not $UninstallRegFile) -and (-not $env:ARODAM_HOME)) {
    try {
        $regPrevPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Arodam"
        if (Test-Path -Path $regPrevPath) {
            $regPrev = Get-ItemProperty -Path $regPrevPath -ErrorAction SilentlyContinue
            $regLoc = [string](Get-JsonProp $regPrev "InstallLocation" "")
            if ($regLoc -and ($regLoc.TrimEnd('\') -ine $InstallDir.TrimEnd('\'))) {
                Write-Warn "Existing Windows Apps entry points to a different InstallDir ($regLoc); updating it to $InstallDir."
            }
        }
    } catch {}
}

$wheel = $null
$effectiveWithPdf = [bool]$WithPdf
if ($Wheelhouse) {
    if (-not (Test-Path -LiteralPath $Wheelhouse)) { Stop-Install "Wheelhouse folder not found: $Wheelhouse" 2 }
    $Wheelhouse = [System.IO.Path]::GetFullPath($Wheelhouse)
    $wheel = Get-ChildItem -LiteralPath $Wheelhouse -Filter "arodam-*.whl" -File |
        Sort-Object { Get-ArodamWheelSortKey $_.Name } | Select-Object -Last 1
    if ($null -eq $wheel) {
        Write-Warn "No arodam-*.whl in $Wheelhouse; falling back to an online install."
    } else {
        Write-Step "Wheelhouse  : $Wheelhouse ($($wheel.Name))"
        $pdfWheel = Get-ChildItem -LiteralPath $Wheelhouse -Filter "pypdf-*.whl" -File | Select-Object -First 1
        if ($WithPdf -and ($null -eq $pdfWheel)) {
            Stop-Install "-WithPdf needs a pypdf-*.whl in the wheelhouse for an offline install." 2
        }
        if ((-not $WithPdf) -and (-not $NoPdf) -and ($null -ne $pdfWheel)) {
            $effectiveWithPdf = $true
            Write-Step "PDF support : bundled $($pdfWheel.Name) (auto-enabled; pass -NoPdf to skip)"
        } elseif ($NoPdf -and ($null -ne $pdfWheel)) {
            Write-Step "PDF support : skipped (-NoPdf)"
        }
    }
}

function Get-PythonVersion([string[]]$cmd) {
    try {
        $exe = $cmd[0]
        $pre = @()
        if ($cmd.Count -gt 1) { $pre = $cmd[1..($cmd.Count - 1)] }
        # Only ASCII is printed, so a non-ASCII install path can never be garbled by console code pages.
        $out = & $exe @pre -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $out) { return $null }
        $ver = @($out)[0].ToString().Trim().Split('.')
        return @{ Major = [int]$ver[0]; Minor = [int]$ver[1]; Exe = $exe; Pre = $pre; Label = ($cmd -join ' ') }
    } catch {
        return $null
    }
}

function Find-Python {
    $cands = @()
    if ($PythonExe) {
        if (-not (Test-Path -LiteralPath $PythonExe)) { Stop-Install "-PythonExe not found: $PythonExe" 2 }
        $cands += , @($PythonExe)
    } else {
        if (Get-Command "py" -ErrorAction SilentlyContinue) { $cands += , @("py", "-3") }
        if (Get-Command "python" -ErrorAction SilentlyContinue) { $cands += , @("python") }
    }
    foreach ($c in $cands) {
        $v = Get-PythonVersion $c
        if ($null -eq $v) { continue }
        if ($v.Major -gt $MinMajor -or ($v.Major -eq $MinMajor -and $v.Minor -ge $MinMinor)) {
            return $v
        }
        Write-Warn "Skipping Python $($v.Major).$($v.Minor) ($($v.Label)); 3.11 or newer is required."
    }
    return $null
}

$python = Find-Python
if ($python) { Write-Step "Python      : $($python.Major).$($python.Minor) ($($python.Label))" }
$uv = Get-Command "uv" -ErrorAction SilentlyContinue

if ($InstallUv -and -not $uv) {
    $uvUrl = "https://astral.sh/uv/install.ps1"
    if ($DryRun) {
        Write-Plan "would download the uv installer from $uvUrl to a temp file, show its SHA-256 and run it"
    } else {
        Write-Step "-InstallUv given: downloading the official uv installer (you asked for this)."
        $tmpUv = Join-Path ([System.IO.Path]::GetTempPath()) ("uv-install-" + [guid]::NewGuid().ToString("N") + ".ps1")
        Invoke-WebRequest -Uri $uvUrl -OutFile $tmpUv -UseBasicParsing
        $hash = (Get-FileHash -LiteralPath $tmpUv -Algorithm SHA256).Hash
        Write-Step "uv installer saved to $tmpUv (SHA-256 $hash)"
        & powershell -NoProfile -ExecutionPolicy Bypass -File $tmpUv
        if ($LASTEXITCODE -ne 0) { Stop-Install "uv installer failed (exit $LASTEXITCODE)." }
        Remove-Item -LiteralPath $tmpUv -Force
        $uvBin = Join-Path $env:USERPROFILE ".local\bin"
        if (Test-Path -LiteralPath (Join-Path $uvBin "uv.exe")) { $env:PATH = "$uvBin;$env:PATH" }
        $uv = Get-Command "uv" -ErrorAction SilentlyContinue
    }
}

# ---------------------------------------------------------------------------
# Choose the method
# ---------------------------------------------------------------------------
$spec = $Package
if ($effectiveWithPdf) { $spec = "$Package[pdf]" }
$method = $null
if ($wheel -and $python) { $method = "venv-offline" }
elseif ($wheel -and $uv) { $method = "uv-offline" }
elseif ($uv) { $method = "uv" }
elseif ($python) { $method = "venv" }
else {
    Write-Host ""
    Write-Host "[arodam] ERROR: no Python 3.11+ and no uv found."
    Write-Host "         Install Python 3.11 or newer from https://www.python.org/downloads/windows/"
    Write-Host "         (via the Python install manager, or tick 'Add python.exe to PATH'), then run install.bat again."
    Write-Host "         Or re-run with -InstallUv to install uv after reviewing it."
    Wait-IfPaused
    exit 3
}
Write-Step "Method      : $method"

$profilesPath = if ($env:ARODAM_HOME) { Join-Path $env:ARODAM_HOME "profiles.json" } else { Join-Path $env:USERPROFILE ".arodam\profiles.json" }
$profilesExisted = Test-Path -LiteralPath $profilesPath
if ($null -ne $prevInfo) {
    $prevProf = Get-JsonProp $prevInfo "profiles_existed_before" $null
    if ($null -ne $prevProf) { $profilesExisted = [bool]$prevProf }
}

$env:PIP_DISABLE_PIP_VERSION_CHECK = "1"
$env:PYTHONPATH = ""
$arodamExe = $null

if ($method -eq "venv-offline" -or $method -eq "venv") {
    $venvPy = Join-Path $InstallDir "Scripts\python.exe"
    $arodamExe = Join-Path $InstallDir "Scripts\arodam.exe"
    $pipArgs = @("-m", "pip", "install", "--upgrade")
    if ($method -eq "venv-offline") {
        $target = $wheel.FullName
        if ($effectiveWithPdf) { $target = "$($wheel.FullName)[pdf]" }
        $pipArgs += @("--force-reinstall", "--no-index", "--find-links", $Wheelhouse, $target)
    } else {
        if ($env:HTTPS_PROXY) { Write-Step "Using HTTPS_PROXY from the environment." }
        $pipArgs += @($spec)
    }
    if ($DryRun) {
        Write-Plan "would create a venv: $($python.Label) -m venv `"$InstallDir`""
        Write-Plan "would run: `"$venvPy`" $($pipArgs -join ' ')"
    } else {
        $needCreateVenv = -not (Test-Path -LiteralPath $venvPy)
        if (-not $needCreateVenv) {
            $prevEap = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            try {
                & $venvPy -c "import sys" 2>&1 | Out-Null
                if ($LASTEXITCODE -ne 0) { $needCreateVenv = $true }
            } catch {
                $needCreateVenv = $true
            } finally {
                $ErrorActionPreference = $prevEap
            }
            if ($needCreateVenv) {
                Write-Warn "Existing virtual environment is broken (base Python may have moved or been removed); recreating it..."
                $defaultDir = if ($env:LOCALAPPDATA) { [System.IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA "arodam\venv")) } else { "" }
                if ((Test-Path -LiteralPath $InfoPath) -or ($defaultDir -and ($InstallDir.TrimEnd('\') -ieq $defaultDir.TrimEnd('\')))) {
                    $null = Stop-VenvProcesses $InstallDir
                    Remove-Item -LiteralPath $InstallDir -Recurse -Force
                } else {
                    Stop-Install "Cannot safely recreate $InstallDir because it does not look like an Arodam-owned venv (missing $InfoName). Choose another -InstallDir or repair that venv manually." 2
                }
            }
        }
        if ($needCreateVenv) {
            Write-Step "Creating virtual environment..."
            $pre = $python.Pre
            & $python.Exe @pre -m venv $InstallDir
            if ($LASTEXITCODE -ne 0) { Stop-Install "python -m venv failed (exit $LASTEXITCODE)." }
            if (-not (Test-Path -LiteralPath $venvPy)) {
                Stop-Install "venv was created, but $venvPy is missing. If you installed Python from Microsoft Store (sandboxed AppData redirection), install standard Python 3.11+ from https://www.python.org/downloads/windows/ and run install.bat again." 3
            }
        }
        if ($isUpgrade -and -not $needCreateVenv) {
            $stoppedGui = Stop-VenvGuiProcesses $InstallDir
            if ($stoppedGui -gt 0) {
                Write-Step "Closed $stoppedGui running Arodam window process(es) before upgrading..."
            }
        }
        Write-Step "Installing $spec ..."
        & $venvPy @pipArgs
        if ($LASTEXITCODE -ne 0) {
            $stopped = Stop-VenvProcesses $InstallDir
            if ($stopped -gt 0) {
                Write-Warn "Stopped $stopped running process(es) under $InstallDir; retrying pip install..."
                & $venvPy @pipArgs
            }
            if ($LASTEXITCODE -ne 0) { Stop-Install "pip install failed (exit $LASTEXITCODE)." }
        }
    }
} else {
    $env:UV_NATIVE_TLS = "1"
    $uvArgs = @("tool", "install", "--force")
    if ($method -eq "uv-offline") {
        $target = $wheel.FullName
        if ($effectiveWithPdf) { $target = "$($wheel.FullName)[pdf]" }
        $uvArgs += @("--no-index", "--find-links", $Wheelhouse, $target)
    } else {
        $uvArgs += @($spec)
    }
    if ($DryRun) {
        Write-Plan "would run: uv $($uvArgs -join ' ')  (UV_NATIVE_TLS=1)"
    } else {
        Write-Step "Installing $spec with uv ..."
        & $uv.Source @uvArgs
        if ($LASTEXITCODE -ne 0) { Stop-Install "uv tool install failed (exit $LASTEXITCODE)." }
    }
    $uvBinDir = $null
    try { $uvBinDir = (& $uv.Source tool dir --bin 2>$null | Select-Object -First 1) } catch { $uvBinDir = $null }
    if (-not $uvBinDir) { $uvBinDir = Join-Path $env:USERPROFILE ".local\bin" }
    $arodamExe = Join-Path $uvBinDir.ToString().Trim() "arodam.exe"
}

# ---------------------------------------------------------------------------
# Verify, record and create Start Menu shortcuts
# ---------------------------------------------------------------------------
$shortcuts = @()
$InstallParent = Split-Path -Parent $InstallDir
$parentLeaf = Split-Path -Leaf $InstallParent
if ($parentLeaf -and ($parentLeaf -ieq "arodam") -and
    ($InstallParent.TrimEnd('\') -ne $rootOfDir.TrimEnd('\')) -and
    (-not $homeDir -or ($InstallParent.TrimEnd('\') -ine ([System.IO.Path]::GetFullPath($homeDir)).TrimEnd('\')))) {
    $UninstallerDir = $InstallParent
} else {
    $UninstallerDir = Join-Path $InstallDir "uninstall"
}
if ($DryRun) {
    $ArodamIco = $null
if (-not $NoShortcuts) {
        Write-Plan "would create `"$(Join-Path $StartMenuDir 'Arodam Launcher.lnk')`""
        Write-Plan "would create `"$(Join-Path $StartMenuDir 'Arodam Atlas.lnk')`""
        Write-Plan "would create `"$(Join-Path $StartMenuDir 'Arodam Doctor.lnk')`""
    }
    Write-Plan "would copy uninstaller scripts to $UninstallerDir"
    Write-Plan "would register per-user Windows Apps uninstall entry (HKCU)"
    Write-Plan "would write $(Join-Path $InstallDir $InfoName)"
    Write-Step "Dry run finished."
    exit 0
}

if (-not (Test-Path -LiteralPath $arodamExe)) { Stop-Install "arodam.exe was not found after install: $arodamExe" }
$verOut = & $arodamExe --version
if ($LASTEXITCODE -ne 0) { Stop-Install "arodam --version failed (exit $LASTEXITCODE)." }
Write-Step "Installed   : $verOut"

if ($isUpgrade) {
    $stateHomeUp = if ($env:ARODAM_HOME) { $env:ARODAM_HOME } else { Join-Path $env:USERPROFILE ".arodam" }
    $connStateFile = Join-Path $stateHomeUp "connect_state.json"
    if ((Test-Path -LiteralPath $connStateFile) -and (Test-Path -LiteralPath $profilesPath)) {
        $prevClients = @()
        try {
            $rawCs = [System.IO.File]::ReadAllText($connStateFile, (New-Object System.Text.UTF8Encoding($false)))
            if ($rawCs -and $rawCs.Trim()) {
                $csObj = $rawCs | ConvertFrom-Json
                foreach ($cl in @("claude", "claude-desktop", "antigravity", "codex")) {
                    $cVal = Get-JsonProp $csObj $cl $null
                    if ($null -ne $cVal) { $prevClients += $cl }
                }
            }
        } catch { $prevClients = @() }
        foreach ($cl in $prevClients) {
            Write-Step "Refreshing AI client integration ($cl) ..."
            $prevEapC = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            try {
                & $arodamExe connect $cl
                if ($LASTEXITCODE -ne 0) {
                    Write-Warn "Could not auto-refresh '$cl' (exit $LASTEXITCODE). Run: `"$arodamExe`" connect $cl"
                }
            } catch {
                Write-Warn "Could not auto-refresh '$cl': $($_.Exception.Message)"
            } finally {
                $ErrorActionPreference = $prevEapC
            }
        }
    }
}

$ArodamIco = $null
if (-not $NoShortcuts) {
    New-Item -ItemType Directory -Force -Path $StartMenuDir | Out-Null
    $shell = New-Object -ComObject WScript.Shell
    $workDir = $env:USERPROFILE

    # Arodam brand icon (assets/arodam.ico inside the installed package) for every shortcut
    $arodamPy = $null
    if ($method -like "venv*") {
        $arodamPy = Join-Path $InstallDir "Scripts\python.exe"
    } else {
        try {
            $uvToolDir = (& $uv.Source tool dir 2>$null | Select-Object -First 1)
            if ($uvToolDir) { $arodamPy = Join-Path $uvToolDir.ToString().Trim() "arodam\Scripts\python.exe" }
        } catch { $arodamPy = $null }
    }
    $ArodamIco = $null
    if ($arodamPy -and (Test-Path -LiteralPath $arodamPy)) {
        # Non-ASCII user folders (e.g. Korean names): make Python print UTF-8 and PowerShell decode it as UTF-8
        $prevOutEnc = $null
        try { $prevOutEnc = [Console]::OutputEncoding; [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch { $prevOutEnc = $null }
        try {
            $icoOut = (& $arodamPy -B -X utf8 -c "import pathlib, arodam; print(pathlib.Path(arodam.__file__).resolve().parent / 'assets' / 'arodam.ico')" 2>$null | Select-Object -First 1)
            if ($icoOut -and (Test-Path -LiteralPath $icoOut.ToString().Trim())) { $ArodamIco = $icoOut.ToString().Trim() }
        } catch { $ArodamIco = $null }
        finally { if ($prevOutEnc) { try { [Console]::OutputEncoding = $prevOutEnc } catch {} } }
    }
    if ($ArodamIco) { Write-Step "Shortcut icon: $ArodamIco" } else { Write-Warn "arodam.ico not found; shortcuts keep the default icon." }
    # Launcher-only icon (emerald star) next to the brand icon; falls back to the brand icon (gold Lodestar)
    $LauncherIco = $ArodamIco
    if ($ArodamIco) {
        $launcherCand = Join-Path (Split-Path -Parent $ArodamIco) "arodam_launcher.ico"
        if (Test-Path -LiteralPath $launcherCand) { $LauncherIco = $launcherCand }
        Write-Step "Launcher icon: $LauncherIco"
    }

    # Native Unicode IShellLinkW writer (avoids WScript.Shell ANSI codepage failures on non-ASCII usernames on en-US Windows)
    if (-not ("ArodamShortcutHelper" -as [type])) {
        Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Text;

[ComImport, Guid("00021401-0000-0000-C000-000000000046")]
internal class ShellLinkCoClass {}

[ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("000214F9-0000-0000-C000-000000000046")]
internal interface IShellLinkW {
    void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszFile, int cch, IntPtr pfd, int fFlags);
    void GetIDList(out IntPtr ppidl);
    void SetIDList(IntPtr pidl);
    void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszName, int cch);
    void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string pszName);
    void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszDir, int cch);
    void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string pszDir);
    void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszArgs, int cch);
    void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string pszArgs);
    void GetHotkey(out short pwHotkey);
    void SetHotkey(short wHotkey);
    void GetShowCmd(out int piShowCmd);
    void SetShowCmd(int iShowCmd);
    void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder pszIconPath, int cch, out int piIcon);
    void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string pszIconPath, int iIcon);
    void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string pszPathRel, int dwReserved);
    void Resolve(IntPtr hwnd, int fFlags);
    void SetPath([MarshalAs(UnmanagedType.LPWStr)] string pszFile);
}

public static class ArodamShortcutHelper {
    public static void Save(string lnkPath, string target, string args, string workDir, string iconPath, string desc) {
        var link = (IShellLinkW)new ShellLinkCoClass();
        try {
            link.SetPath(target);
            if (!string.IsNullOrEmpty(args)) link.SetArguments(args);
            if (!string.IsNullOrEmpty(workDir)) link.SetWorkingDirectory(workDir);
            if (!string.IsNullOrEmpty(iconPath)) link.SetIconLocation(iconPath, 0);
            if (!string.IsNullOrEmpty(desc)) link.SetDescription(desc);
            ((IPersistFile)link).Save(lnkPath, false);
        } finally {
            Marshal.FinalReleaseComObject(link);
        }
    }
}
"@
    }

    $launcherLnk = Join-Path $StartMenuDir "Arodam Launcher.lnk"
    $venvPyw = Join-Path $InstallDir "Scripts\pythonw.exe"
    if (($method -like "venv*") -and (Test-Path -LiteralPath $venvPyw)) {
        $lTarget = $venvPyw
        $lArgs = "-P -B -X utf8 -m arodam.gui"
    } else {
        $lTarget = $arodamExe
        $lArgs = "gui"
    }
    [ArodamShortcutHelper]::Save($launcherLnk, $lTarget, $lArgs, $workDir, $LauncherIco, "Open Arodam Launcher (GUI setup, folders, AI connect, Atlas)")
    $shortcuts += $launcherLnk

    $atlasLnk = Join-Path $StartMenuDir "Arodam Atlas.lnk"
    # Isolated app window (Edge/Chrome --app) with no console; closing the window stops the live server.
    if (($method -like "venv*") -and (Test-Path -LiteralPath $venvPyw)) {
        $aTarget = $venvPyw
        $aArgs = "-P -B -X utf8 -m arodam atlas --live --app"
    } else {
        $aTarget = $arodamExe
        $aArgs = "atlas --live --app"
    }
    [ArodamShortcutHelper]::Save($atlasLnk, $aTarget, $aArgs, $workDir, $ArodamIco, "Open Arodam Atlas (3D map of your AI memory)")
    $shortcuts += $atlasLnk

    $doctorLnk = Join-Path $StartMenuDir "Arodam Doctor.lnk"
    $comspec = $env:ComSpec
    if (-not $comspec) { $comspec = Join-Path $env:SystemRoot "System32\cmd.exe" }
    [ArodamShortcutHelper]::Save($doctorLnk, $comspec, "/k `"`"$arodamExe`" doctor`"", $workDir, $ArodamIco, "Run Arodam Doctor (read-only health check)")
    $shortcuts += $doctorLnk
    if ($shell) { [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($shell) }
    Write-Step "Start Menu shortcuts created in $StartMenuDir"
    # Refresh the Explorer icon cache so replaced shortcut icons show up (fail-open; skipped in isolated ARODAM_HOME test runs)
    if (-not $env:ARODAM_HOME) {
        $ie4 = Join-Path $env:SystemRoot "System32\ie4uinit.exe"
        if (Test-Path -LiteralPath $ie4) { try { & $ie4 -show 2>$null | Out-Null } catch {} }
    }
}

# Add Scripts folder to User PATH for venv installs (skipped in isolated ARODAM_HOME runs unless -PathEnvFile is set)
$prevPathAdded = [bool](Get-JsonProp $prevInfo "path_added" $false)
$prevPathEntry = [string](Get-JsonProp $prevInfo "path_entry" "")
$pathAdded = $prevPathAdded
$pathEntry = $prevPathEntry
if (($method -like "venv*") -and -not $NoPath) {
    $scriptsDir = Join-Path $InstallDir "Scripts"
    $useFile = [bool]$PathEnvFile
    $allowHkcu = (-not $useFile) -and (-not $env:ARODAM_HOME)
    if ($useFile -or $allowHkcu) {
        $curPath = ""
        if ($useFile) {
            if (Test-Path -LiteralPath $PathEnvFile) {
                $curPath = [System.IO.File]::ReadAllText($PathEnvFile, (New-Object System.Text.UTF8Encoding($false))).Trim()
            }
        } else {
            $curPath = [Environment]::GetEnvironmentVariable("Path", "User")
            if ($null -eq $curPath) { $curPath = "" }
        }
        $parts = @($curPath -split ';' | Where-Object { $_ -and $_.Trim() })
        $normTarget = $scriptsDir.TrimEnd('\').ToLowerInvariant()
        $exists = $false
        foreach ($pt in $parts) {
            if ($pt.Trim().TrimEnd('\').ToLowerInvariant() -eq $normTarget) { $exists = $true; break }
        }
        if (-not $exists) {
            $newParts = $parts + @($scriptsDir)
            $newPath = ($newParts -join ';')
            if ($useFile) {
                Write-Utf8NoBom $PathEnvFile ($newPath + "`n")
            } else {
                [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
            }
            $pathAdded = $true
            $pathEntry = $scriptsDir
            Write-Step "Added to User PATH: $scriptsDir"
        } elseif ($isUpgrade -or $prevPathAdded) {
            # Preserve prior ownership (and self-heal 0.9.7/corrupt install records where path_added was lost)
            $pathAdded = $true
            $pathEntry = if ($prevPathEntry) { $prevPathEntry } else { $scriptsDir }
        }
    }
}

New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null

# Keep a local copy of uninstall.ps1 and uninstall.bat so the user can still uninstall after deleting the ZIP
$uninstallerCopied = @()
$installedUninstPs1 = ""
New-Item -ItemType Directory -Force -Path $UninstallerDir | Out-Null
foreach ($uName in @("uninstall.ps1", "uninstall.bat")) {
    $uSrc = Join-Path $ScriptDir $uName
    $uDst = Join-Path $UninstallerDir $uName
    if (Test-Path -LiteralPath $uSrc) {
        $srcFull = [System.IO.Path]::GetFullPath($uSrc)
        $dstFull = [System.IO.Path]::GetFullPath($uDst)
        if ($srcFull -ine $dstFull) {
            Copy-Item -LiteralPath $uSrc -Destination $uDst -Force
        }
        $uninstallerCopied += $uDst
        if ($uName -eq "uninstall.ps1") { $installedUninstPs1 = $uDst }
    }
}
if ($uninstallerCopied.Count -gt 0) {
    Write-Step "Uninstaller : $UninstallerDir"
}

# Register in per-user Windows Settings > Apps (HKCU, no administrator rights required)
$uninstallRegKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Arodam"
$uninstallRegAdded = $false
$useRegFile = [bool]$UninstallRegFile
$allowRegHkcu = (-not $useRegFile) -and (-not $env:ARODAM_HOME)
if ($installedUninstPs1 -and ($useRegFile -or $allowRegHkcu)) {
    $dispVer = ([string]$verOut).Trim()
    if ($dispVer -match '([0-9]+\.[0-9]+\.[0-9]+[^\s)]*)') { $dispVer = $Matches[1] }
    $quietCmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$installedUninstPs1`" -InstallDir `"$InstallDir`" -StartMenuDir `"$StartMenuDir`""
    $interCmd = "$quietCmd -PauseOnExit"
    $regData = @{
        DisplayName          = "Arodam Atlas"
        DisplayVersion       = $dispVer
        Publisher            = "BUCHO"
        InstallLocation      = $InstallDir
        UninstallString      = $interCmd
        QuietUninstallString = $quietCmd
        NoModify             = 1
        NoRepair             = 1
    }
    if ($ArodamIco) { $regData["DisplayIcon"] = $ArodamIco }
    if ($useRegFile) {
        $regDir = Split-Path -Parent $UninstallRegFile
        if ($regDir) { New-Item -ItemType Directory -Force -Path $regDir | Out-Null }
        $regJson = @"
{
  "key": $(ConvertTo-JsonString $uninstallRegKey),
  "DisplayName": $(ConvertTo-JsonString $regData["DisplayName"]),
  "DisplayVersion": $(ConvertTo-JsonString $regData["DisplayVersion"]),
  "Publisher": $(ConvertTo-JsonString $regData["Publisher"]),
  "DisplayIcon": $(ConvertTo-JsonString $(if ($ArodamIco) { $ArodamIco } else { "" })),
  "InstallLocation": $(ConvertTo-JsonString $InstallDir),
  "UninstallString": $(ConvertTo-JsonString $interCmd),
  "QuietUninstallString": $(ConvertTo-JsonString $quietCmd),
  "NoModify": 1,
  "NoRepair": 1
}
"@
        Write-Utf8NoBom $UninstallRegFile ($regJson -replace "`r`n", "`n")
        $uninstallRegAdded = $true
    } else {
        try {
            New-Item -Path $uninstallRegKey -Force | Out-Null
            foreach ($k in @("DisplayName", "DisplayVersion", "Publisher", "DisplayIcon", "InstallLocation", "UninstallString", "QuietUninstallString")) {
                if ($regData.ContainsKey($k) -and $regData[$k]) {
                    New-ItemProperty -Path $uninstallRegKey -Name $k -Value ([string]$regData[$k]) -PropertyType String -Force | Out-Null
                }
            }
            New-ItemProperty -Path $uninstallRegKey -Name "NoModify" -Value 1 -PropertyType DWord -Force | Out-Null
            New-ItemProperty -Path $uninstallRegKey -Name "NoRepair" -Value 1 -PropertyType DWord -Force | Out-Null
            $uninstallRegAdded = $true
            Write-Step "Registered in Windows Settings > Apps (HKCU, no admin)"
        } catch {
            Write-Warn "Could not register Windows Apps uninstall entry: $($_.Exception.Message)"
        }
    }
}

$scJson = ($shortcuts | ForEach-Object { ConvertTo-JsonString $_ }) -join ", "
$unJson = ($uninstallerCopied | ForEach-Object { ConvertTo-JsonString $_ }) -join ", "
$info = @"
{
  "installer": "arodam-install.ps1",
  "version": $(ConvertTo-JsonString ([string]$verOut)),
  "method": $(ConvertTo-JsonString $method),
  "arodam_exe": $(ConvertTo-JsonString $arodamExe),
  "start_menu_dir": $(ConvertTo-JsonString $StartMenuDir),
  "shortcuts": [$scJson],
  "uninstaller_dir": $(ConvertTo-JsonString $UninstallerDir),
  "uninstaller_files": [$unJson],
  "uninstall_reg_added": $(if ($uninstallRegAdded) { "true" } else { "false" }),
  "uninstall_reg_key": $(ConvertTo-JsonString $uninstallRegKey),
  "path_added": $(if ($pathAdded) { "true" } else { "false" }),
  "path_entry": $(ConvertTo-JsonString $pathEntry),
  "profiles_existed_before": $(if ($profilesExisted) { "true" } else { "false" }),
  "installed_utc": $(ConvertTo-JsonString ((Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")))
}
"@
Write-Utf8NoBom (Join-Path $InstallDir $InfoName) ($info -replace "`r`n", "`n")

Write-Host ""
if ($isUpgrade) {
    Write-Step "Upgrade complete. Next steps:"
    Write-Host "    1. Restart any running AI apps (Claude Code, Claude Desktop, Antigravity, Codex)."
    Write-Host "    2. Refresh installed AI skills/hooks if needed: `"$arodamExe`" connect all"
    Write-Host "    3. Open Start Menu > Arodam > Arodam Launcher   (or run: `"$arodamExe`" gui)"
} else {
    Write-Step "Done. Next steps:"
    Write-Host "    Open Start Menu > Arodam > Arodam Launcher   (or run: `"$arodamExe`" gui)"
    Write-Host "    Or from terminal:"
    Write-Host "      `"$arodamExe`" quickstart"
    Write-Host "      `"$arodamExe`" init --knowledge-dir `"<your cloud or local folder>\KNOWLEDGE`""
    Write-Host "      `"$arodamExe`" connect claude      (or antigravity / codex / all)"
    Write-Host "      `"$arodamExe`" atlas --open"
}
if (($method -like "venv*") -and -not $pathAdded) {
    Write-Host "    Tip: add `"$(Join-Path $InstallDir 'Scripts')`" to your user PATH to type just 'arodam'."
}
Wait-IfPaused
exit 0
