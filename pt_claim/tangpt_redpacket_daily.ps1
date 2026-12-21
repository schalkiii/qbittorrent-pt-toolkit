# TangPT red-packet daemon daily launcher (invoked by Windows Task Scheduler at 00:00)
# Default: headless HTTP mode (--http, Cookie + site PoW fallback), no browser or WebBridge needed.
# Fallback: pass -Browser to use the old Kimi WebBridge UI mode (requires 127.0.0.1:10086).
param([switch]$Browser)

$ErrorActionPreference = 'SilentlyContinue'
$WorkDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$LogDir  = Join-Path $WorkDir "logs"
$PyExe   = "C:\Users\Schal\.workbuddy\binaries\python\versions\3.14.3\python.exe"
if (-not (Test-Path -LiteralPath $PyExe)) { $PyExe = "python" }
$PidFile = Join-Path $LogDir "tangpt_redpacket.pid"
$SchLog  = Join-Path $LogDir "tangpt_redpacket.scheduler.log"
$CookieFile = Join-Path $WorkDir "data\sites_edge.yaml"

function Stamp { "[{0:yyyy-MM-dd HH:mm:ss}]" -f (Get-Date) }
function Log($msg) {
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
    Add-Content -Path $SchLog -Value "$(Stamp) $msg"
}

Set-Location $WorkDir

# 1) Anti-reentry: skip if a daemon PID is already alive
if (Test-Path $PidFile) {
    $pidv = (Get-Content $PidFile -ErrorAction SilentlyContinue) -as [int]
    if ($pidv -and (Get-Process -Id $pidv -ErrorAction SilentlyContinue)) {
        Log "skip: daemon PID $pidv still running, not starting again"
        exit 0
    }
}

$ModeArgs = @()
if ($Browser) {
    $ModeLabel = "browser"

    # 2) Verify kimi-webbridge port is reachable (browser extension must be connected)
    $tcp = New-Object System.Net.Sockets.TcpClient
    try {
        $tcp.Connect("127.0.0.1", 10086)
        $bridgeOk = $true
    } catch {
        $bridgeOk = $false
    } finally {
        if ($tcp.Connected) { $tcp.Close() }
        $tcp.Dispose()
    }
    if (-not $bridgeOk) {
        Log "skip: kimi-webbridge (127.0.0.1:10086) unreachable - browser extension not connected, not starting daemon"
        exit 0
    }
} else {
    $ModeLabel = "http"
    if (-not (Test-Path -LiteralPath $CookieFile)) {
        Log "skip: cookie file missing ($CookieFile), not starting daemon"
        exit 0
    }
    $ModeArgs = @("--http", "--cookie-file", "data\sites_edge.yaml")
}

# 3) Launch the daemon (background, hidden window)
Log "starting TangPT red-packet daemon (00:00 scheduled task, mode=$ModeLabel)"
Start-Process -FilePath $PyExe -ArgumentList (@(
    "tangpt_redpacket.py"
) + $ModeArgs + @(
    "--watch", "--until", "23:59",
    "--idle-interval", "180", "--stall-cooldown", "45", "--batch-max", "20"
)) -WorkingDirectory $WorkDir -WindowStyle Hidden
Log "launch command dispatched"