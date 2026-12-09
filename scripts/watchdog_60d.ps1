<#
.SYNOPSIS
  Windows Watchdog & Sleep-Guard for XAUUSD AI TRADER v2.1 (60-Day Paper Campaign)

.DESCRIPTION
  Monitors the active Paper Simulation Daemon (data/paper_trading.lock +
  data/sifting_24h_telemetry.json + Tradewill Global MT5 Terminal), prevents
  Windows idle sleep while active, and relaunches the exact approved paper-only
  daemon command ONLY if the tracked process has exited.

  STRICT PAPER SAFETY:
  - Preserves ACTIVE_BROKER="paper", ENABLE_TRADEWILL_ADAPTER=false, UNVERIFIED specs.
  - Never calls order_send() or modifies data/paper_trading.db*.
  - Enforces single-instance lock & cooldown protection (never spawns duplicates).

.EXAMPLE
  # One-shot read-only check without relaunching anything:
  powershell -ExecutionPolicy Bypass -File scripts\watchdog_60d.ps1 -CheckOnce -DryRun

.EXAMPLE
  # Run continuous watchdog + sleep guard in standalone PowerShell:
  powershell -ExecutionPolicy Bypass -File scripts\watchdog_60d.ps1 -KeepAwake -AutoStartMT5
#>
param(
    [int]$IntervalSec = 60,
    [int]$MaxRestartsPerHour = 5,
    [int]$RestartCooldownSec = 60,
    [switch]$KeepAwake = $true,
    [switch]$AutoStartMT5 = $false,
    [switch]$CheckOnce = $false,
    [switch]$DryRun = $false
)

$ErrorActionPreference = "Stop"

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$LockPath = Join-Path $ProjectRoot "data\paper_trading.lock"
$TelemetryPath = Join-Path $ProjectRoot "data\sifting_24h_telemetry.json"
$LogDir = Join-Path $ProjectRoot "logs"
$Mt5Exe = "C:\Program Files\Tradewill Global MT5 Terminal\terminal64.exe"
$DaemonArgs = @(
    "-m", "backend.api.server",
    "--with-daemon",
    "--provider", "mt5_readonly",
    "--strategy", "c2_e4_trail_25x",
    "--allow-mt5-official"
)

if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

function Write-WatchdogLog {
    param([string]$Message, [string]$Level = "INFO")
    $ts = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    $line = "[$ts] [$Level] $Message"
    Write-Host $line
    $logFile = Join-Path $LogDir ("daemon_watchdog_" + (Get-Date).ToUniversalTime().ToString("yyyyMMdd") + ".log")
    Add-Content -Path $logFile -Value $line -Encoding UTF8
}

# Win32 SetThreadExecutionState helper to keep PC awake while monitoring
if ($KeepAwake -and -not $CheckOnce) {
    try {
        Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class PowerGuard {
    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern uint SetThreadExecutionState(uint esFlags);
    public const uint ES_CONTINUOUS = 0x80000000;
    public const uint ES_SYSTEM_REQUIRED = 0x00000001;
}
"@ -ErrorAction SilentlyContinue | Out-Null
        [PowerGuard]::SetThreadExecutionState([PowerGuard]::ES_CONTINUOUS -bor [PowerGuard]::ES_SYSTEM_REQUIRED) | Out-Null
        Write-WatchdogLog "Windows idle sleep inhibition ACTIVE (ES_SYSTEM_REQUIRED)."
    } catch {
        Write-WatchdogLog "Warning: Could not enable Win32 sleep inhibition ($($_.Exception.Message)). Disable sleep manually in Windows Power settings." "WARN"
    }
}

function Get-LockDaemonStatus {
    $result = [ordered]@{
        pid_in_lock = $null
        process_alive = $false
        command_line = $null
        mt5_running = $false
        telemetry_age_sec = $null
        daemon_status = $null
        valid_quotes = $null
        day_index = $null
        spread_pts = $null
    }

    $mt5Procs = Get-Process -Name "terminal64" -ErrorAction SilentlyContinue
    if ($mt5Procs) {
        $result.mt5_running = $true
    }

    if (Test-Path $LockPath) {
        try {
            $lockObj = Get-Content -Path $LockPath -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($lockObj.pid) {
                $pidVal = [int]$lockObj.pid
                $result.pid_in_lock = $pidVal
                $proc = Get-Process -Id $pidVal -ErrorAction SilentlyContinue
                if ($proc -and -not $proc.HasExited) {
                    $result.process_alive = $true
                    try {
                        $cim = Get-CimInstance Win32_Process -Filter "ProcessId=$pidVal" -ErrorAction SilentlyContinue
                        if ($cim) { $result.command_line = $cim.CommandLine }
                    } catch { }
                }
            }
        } catch {
            Write-WatchdogLog "Could not parse lock file: $($_.Exception.Message)" "WARN"
        }
    }

    if (Test-Path $TelemetryPath) {
        try {
            $tel = Get-Content -Path $TelemetryPath -Raw -Encoding UTF8 | ConvertFrom-Json
            $result.daemon_status = $tel.daemon_status
            if ($tel.snapshot_timestamp_utc) {
                $snapDt = [DateTimeOffset]::Parse($tel.snapshot_timestamp_utc).ToUniversalTime()
                $nowDt = [DateTimeOffset]::UtcNow
                $result.telemetry_age_sec = [math]::Round(($nowDt - $snapDt).TotalSeconds, 1)
            }
            if ($tel.observation_runtime) {
                $result.valid_quotes = $tel.observation_runtime.valid_quotes_count
                $result.day_index = $tel.observation_runtime.observation_day_index
            }
            if ($tel.feed_monitor_telemetry) {
                $result.spread_pts = $tel.feed_monitor_telemetry.last_spread_points
            }
        } catch { }
    }

    return $result
}

$restartHistory = [System.Collections.Generic.List[datetime]]::new()
$lastRestartUtc = [datetime]::MinValue

Write-WatchdogLog "Watchdog started for $ProjectRoot (Interval=${IntervalSec}s, CheckOnce=$CheckOnce, DryRun=$DryRun)"

try {
    while ($true) {
        $st = Get-LockDaemonStatus
        $mt5Txt = if ($st.mt5_running) { "UP" } else { "DOWN" }

        if ($st.process_alive) {
            Write-WatchdogLog (
                "OK | Daemon PID=$($st.pid_in_lock) ALIVE | MT5=$mt5Txt | Day=$($st.day_index) | " +
                "Quotes=$($st.valid_quotes) | Spread=$($st.spread_pts)pts | SnapAge=$($st.telemetry_age_sec)s"
            )
        } else {
            Write-WatchdogLog (
                "ALERT | Daemon NOT running (LockPID=$($st.pid_in_lock), SnapStatus=$($st.daemon_status), " +
                "SnapAge=$($st.telemetry_age_sec)s, MT5=$mt5Txt)"
            ) "WARN"

            if ($DryRun) {
                Write-WatchdogLog "DRY-RUN: Relaunch skipped."
            } else {
                $nowUtc = (Get-Date).ToUniversalTime()
                # Prune restart timestamps older than 1 hour
                for ($i = $restartHistory.Count - 1; $i -ge 0; $i--) {
                    if (($nowUtc - $restartHistory[$i]).TotalSeconds -gt 3600) {
                        $restartHistory.RemoveAt($i)
                    }
                }

                $sinceLast = ($nowUtc - $lastRestartUtc).TotalSeconds
                if ($restartHistory.Count -ge $MaxRestartsPerHour) {
                    Write-WatchdogLog "Restart rate limit reached ($MaxRestartsPerHour/hour). Manual check required!" "ERROR"
                } elseif ($sinceLast -lt $RestartCooldownSec) {
                    Write-WatchdogLog "Waiting cooldown (${RestartCooldownSec}s) before relaunch..." "WARN"
                } else {
                    if (-not $st.mt5_running -and $AutoStartMT5 -and (Test-Path $Mt5Exe)) {
                        Write-WatchdogLog "Starting Tradewill Global MT5 Terminal ($Mt5Exe)..."
                        Start-Process -FilePath $Mt5Exe | Out-Null
                        Start-Sleep -Seconds 15
                    }

                    if (-not (Test-Path $PythonExe)) {
                        Write-WatchdogLog "Missing .venv Python at $PythonExe; cannot launch." "ERROR"
                    } else {
                        $outLog = Join-Path $LogDir "daemon_stdout.log"
                        $errLog = Join-Path $LogDir "daemon_stderr.log"
                        Write-WatchdogLog "Relaunching PaperSimulationDaemon via $PythonExe $($DaemonArgs -join ' ')..."
                        $proc = Start-Process -FilePath $PythonExe `
                            -ArgumentList $DaemonArgs `
                            -WorkingDirectory $ProjectRoot `
                            -RedirectStandardOutput $outLog `
                            -RedirectStandardError $errLog `
                            -PassThru `
                            -WindowStyle Minimized
                        $lastRestartUtc = $nowUtc
                        $restartHistory.Add($nowUtc)
                        Write-WatchdogLog "Launched replacement Daemon PID=$($proc.Id)."
                    }
                }
            }
        }

        if ($CheckOnce) {
            break
        }
        Start-Sleep -Seconds ([math]::Max(10, $IntervalSec))
    }
} finally {
    if ($KeepAwake -and -not $CheckOnce) {
        try {
            [PowerGuard]::SetThreadExecutionState([PowerGuard]::ES_CONTINUOUS) | Out-Null
        } catch { }
    }
}
