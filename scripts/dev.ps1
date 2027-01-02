[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet("start", "stop", "status", "logs", "help")]
    [string]$Command = "start",

    [Parameter()]
    [string]$Component = "all",

    [Parameter()]
    [int]$Tail = 40,

    [Parameter()]
    [switch]$Follow
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$WorkspaceRoot = (Resolve-Path (Join-Path $RepoRoot "..")).Path
$BackendDir = Join-Path $RepoRoot "backend"
$FrontendDir = Join-Path $RepoRoot "frontend"
$DevStateDir = Join-Path $PSScriptRoot ".dev"
$LogsDir = Join-Path $DevStateDir "logs"
$StateFile = Join-Path $DevStateDir "state.json"
$MutexName = "Local\SentinelFlowDevLauncher"

$AllComponentNames = @(
    "identity",
    "core_api",
    "query",
    "worker",
    "heavy_compute",
    "continuous_telemetry",
    "gateway",
    "frontend"
)

function Invoke-WithLauncherLock {
    param([scriptblock]$Action)
    $mutex = New-Object System.Threading.Mutex($false, $MutexName)
    $acquired = $false
    try {
        try {
            $acquired = $mutex.WaitOne(5000)
        } catch [System.Threading.AbandonedMutexException] {
            $acquired = $true
        }
        if (-not $acquired) {
            throw "Another SentinelFlow launcher operation is currently in progress. Wait and try again."
        }
        & $Action
    } finally {
        if ($acquired) {
            try { $mutex.ReleaseMutex() } catch { }
        }
        $mutex.Dispose()
    }
}

function Resolve-PythonExe {
    $candidates = @(
        (Join-Path $RepoRoot ".venv\Scripts\python.exe"),
        (Join-Path $WorkspaceRoot ".venv\Scripts\python.exe")
    )
    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) {
            return (Resolve-Path $candidate).Path
        }
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) {
        return $cmd.Source
    }
    throw "Python executable not found. Expected .venv\Scripts\python.exe under '$RepoRoot' or '$WorkspaceRoot'."
}

function Resolve-NpmCmd {
    $cmd = Get-Command npm.cmd -ErrorAction SilentlyContinue
    if ($cmd) {
        return $cmd.Source
    }
    $fallback = Get-Command npm -ErrorAction SilentlyContinue
    if ($fallback) {
        return $fallback.Source
    }
    throw "npm not found on PATH. Install Node.js/npm to run the frontend."
}

function Import-DotEnvIfPresent {
    $envFiles = @(
        (Join-Path $RepoRoot ".env"),
        (Join-Path $WorkspaceRoot ".env")
    )
    foreach ($file in $envFiles) {
        if (-not (Test-Path $file)) {
            continue
        }
        foreach ($rawLine in Get-Content -Path $file -Encoding UTF8) {
            $line = $rawLine.Trim()
            if (-not $line -or $line.StartsWith("#")) {
                continue
            }
            $eqIndex = $line.IndexOf("=")
            if ($eqIndex -le 0) {
                continue
            }
            $key = $line.Substring(0, $eqIndex).Trim()
            $val = $line.Substring($eqIndex + 1).Trim()
            if (($val.StartsWith('"') -and $val.EndsWith('"')) -or ($val.StartsWith("'") -and $val.EndsWith("'"))) {
                if ($val.Length -ge 2) {
                    $val = $val.Substring(1, $val.Length - 2)
                }
            }
            # Preserve already-set PowerShell environment variables
            $existing = [Environment]::GetEnvironmentVariable($key, "Process")
            if ([string]::IsNullOrWhiteSpace($existing) -and -not [string]::IsNullOrWhiteSpace($val)) {
                [Environment]::SetEnvironmentVariable($key, $val, "Process")
            }
        }
    }
}

function Ensure-ControlSecret {
    param([string]$PythonExe)
    $current = [Environment]::GetEnvironmentVariable("SENTINELFLOW_INTERNAL_CONTROL_SECRET", "Process")
    if ([string]::IsNullOrWhiteSpace($current) -or $current -eq "replace-with-random-secret" -or $current.Length -lt 16) {
        $generated = (& $PythonExe -c "import secrets; print(secrets.token_urlsafe(32))").Trim()
        if ([string]::IsNullOrWhiteSpace($generated)) {
            throw "Failed to generate ephemeral SENTINELFLOW_INTERNAL_CONTROL_SECRET."
        }
        [Environment]::SetEnvironmentVariable("SENTINELFLOW_INTERNAL_CONTROL_SECRET", $generated, "Process")
        Write-Host "[dev] Generated ephemeral SENTINELFLOW_INTERNAL_CONTROL_SECRET for this session." -ForegroundColor DarkGray
    }
}

function Ensure-TelemetryDatabaseUrl {
    $telemetryUrl = [Environment]::GetEnvironmentVariable("SENTINELFLOW_TELEMETRY_DATABASE_URL", "Process")
    if (-not [string]::IsNullOrWhiteSpace($telemetryUrl)) {
        return
    }
    $dbUrl = [Environment]::GetEnvironmentVariable("DATABASE_URL", "Process")
    if (-not [string]::IsNullOrWhiteSpace($dbUrl)) {
        [Environment]::SetEnvironmentVariable("SENTINELFLOW_TELEMETRY_DATABASE_URL", $dbUrl.Trim(), "Process")
        Write-Host "[dev] Inherited SENTINELFLOW_TELEMETRY_DATABASE_URL from DATABASE_URL for this session." -ForegroundColor DarkGray
        return
    }
    throw "Continuous telemetry requires SENTINELFLOW_TELEMETRY_DATABASE_URL or DATABASE_URL. Set one in your PowerShell environment or .env and retry."
}

function Get-ComponentDefinitions {
    param([string]$PythonExe, [string]$NpmCmd)
    return @(
        [ordered]@{ Name = "identity";             Port = 8001;  ControlPort = 18001; HealthUrl = "http://127.0.0.1:8001/health";       WorkDir = $BackendDir;  Exe = $PythonExe; Args = @("-m", "app.services.runner", "--service", "identity") },
        [ordered]@{ Name = "core_api";             Port = 8002;  ControlPort = 18002; HealthUrl = "http://127.0.0.1:8002/health";       WorkDir = $BackendDir;  Exe = $PythonExe; Args = @("-m", "app.services.runner", "--service", "core_api") },
        [ordered]@{ Name = "query";                Port = 8003;  ControlPort = 18003; HealthUrl = "http://127.0.0.1:8003/health";       WorkDir = $BackendDir;  Exe = $PythonExe; Args = @("-m", "app.services.runner", "--service", "query") },
        [ordered]@{ Name = "worker";               Port = 8004;  ControlPort = 18004; HealthUrl = "http://127.0.0.1:8004/health";       WorkDir = $BackendDir;  Exe = $PythonExe; Args = @("-m", "app.services.runner", "--service", "worker") },
        [ordered]@{ Name = "heavy_compute";        Port = 8005;  ControlPort = 18005; HealthUrl = "http://127.0.0.1:8005/health";       WorkDir = $BackendDir;  Exe = $PythonExe; Args = @("-m", "app.services.runner", "--service", "heavy_compute") },
        [ordered]@{ Name = "continuous_telemetry"; Port = $null; ControlPort = $null; HealthUrl = $null;                                WorkDir = $BackendDir;  Exe = $PythonExe; Args = @("-m", "app.monitoring.continuous") },
        [ordered]@{ Name = "gateway";              Port = 8000;  ControlPort = $null; HealthUrl = "http://127.0.0.1:8000/api/v1/health"; WorkDir = $BackendDir;  Exe = $PythonExe; Args = @("-m", "uvicorn", "app.main:app", "--app-dir", $BackendDir, "--host", "127.0.0.1", "--port", "8000", "--log-level", "warning") },
        [ordered]@{ Name = "frontend";             Port = 5173;  ControlPort = $null; HealthUrl = "http://127.0.0.1:5173/";             WorkDir = $FrontendDir; Exe = $NpmCmd;    Args = @("run", "dev") }
    )
}

function Test-PortListening {
    param([int]$Port)
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        $connected = $iar.AsyncWaitHandle.WaitOne(250, $false)
        if ($connected) {
            $client.EndConnect($iar)
            return $true
        }
        return $false
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Test-HttpHealthy {
    param([string]$Url)
    if ([string]::IsNullOrWhiteSpace($Url)) {
        return $false
    }
    try {
        $resp = Invoke-WebRequest -Uri $Url -Method Get -TimeoutSec 2 -UseBasicParsing
        return ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 300)
    } catch {
        return $false
    }
}

function Test-ContinuousTelemetryFresh {
    param([int]$MaxAgeSeconds = 20)
    try {
        $resp = Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/v1/metrics/latest?scope=continuous&limit=10" -Method Get -TimeoutSec 5
        if ($null -eq $resp -or $null -eq $resp.samples) {
            return $false
        }
        $nowUtc = [DateTime]::UtcNow
        foreach ($sample in $resp.samples) {
            if ($sample.source -ne "service" -or $null -ne $sample.experimentId) {
                continue
            }
            if ($sample.metadata -and $sample.metadata.collection_mode -eq "continuous" -and $sample.observedAt) {
                $observed = if ($sample.observedAt -is [DateTime]) {
                    $sample.observedAt.ToUniversalTime()
                } else {
                    [DateTime]::Parse([string]$sample.observedAt, [System.Globalization.CultureInfo]::InvariantCulture, [System.Globalization.DateTimeStyles]::AdjustToUniversal)
                }
                $age = ($nowUtc - $observed).TotalSeconds
                if ($age -ge -5 -and $age -le $MaxAgeSeconds) {
                    return $true
                }
            }
        }
        return $false
    } catch {
        return $false
    }
}

function Read-StateEntries {
    if (-not (Test-Path $StateFile)) {
        return @()
    }
    try {
        $raw = Get-Content -Path $StateFile -Raw -Encoding UTF8
        if ([string]::IsNullOrWhiteSpace($raw)) {
            return @()
        }
        $parsed = $raw | ConvertFrom-Json
        if ($null -eq $parsed) {
            return @()
        }
        $items = if ($parsed -is [System.Array]) { @($parsed) } else { @($parsed) }
        return @($items | Where-Object { $null -ne $_ -and $null -ne $_.pid -and $null -ne $_.name })
    } catch {
        Write-Host "[dev] Warning: ignoring malformed state file at '$StateFile'." -ForegroundColor Yellow
        return @()
    }
}

function Save-StateEntries {
    param([array]$Entries)
    if (-not (Test-Path $DevStateDir)) {
        New-Item -ItemType Directory -Path $DevStateDir -Force | Out-Null
    }
    if ($Entries.Count -eq 0) {
        if (Test-Path $StateFile) {
            Remove-Item -Path $StateFile -Force -ErrorAction SilentlyContinue
        }
        return
    }
    $tmpFile = "$StateFile.tmp"
    $json = ConvertTo-Json -InputObject @($Entries) -Depth 4
    Set-Content -Path $tmpFile -Value $json -Encoding UTF8
    Move-Item -Path $tmpFile -Destination $StateFile -Force
}

function Test-OwnedProcessRunning {
    param($Entry)
    if ($null -eq $Entry -or $null -eq $Entry.pid) {
        return $false
    }
    $proc = Get-Process -Id ([int]$Entry.pid) -ErrorAction SilentlyContinue
    if ($null -eq $proc -or $proc.HasExited) {
        return $false
    }
    if ($Entry.processName -and $proc.ProcessName -ne $Entry.processName) {
        return $false
    }
    if ($Entry.startTimeUtc) {
        try {
            $recorded = [DateTime]::Parse([string]$Entry.startTimeUtc).ToUniversalTime()
            $diff = [Math]::Abs(($proc.StartTime.ToUniversalTime() - $recorded).TotalSeconds)
            if ($diff -gt 5) {
                return $false
            }
        } catch {
            # Fail closed: never assume ownership if StartTime cannot be verified
            return $false
        }
    }
    return $true
}

function Get-DescendantPids {
    param([int]$RootPid)
    $all = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Select-Object ProcessId, ParentProcessId)
    $childrenByParent = @{}
    foreach ($p in $all) {
        $ppid = [int]$p.ParentProcessId
        if (-not $childrenByParent.ContainsKey($ppid)) {
            $childrenByParent[$ppid] = New-Object System.Collections.ArrayList
        }
        [void]$childrenByParent[$ppid].Add([int]$p.ProcessId)
    }
    $collected = New-Object System.Collections.ArrayList
    $queue = New-Object System.Collections.Queue
    $queue.Enqueue($RootPid)
    while ($queue.Count -gt 0) {
        $curr = [int]$queue.Dequeue()
        if ($childrenByParent.ContainsKey($curr)) {
            foreach ($childPid in $childrenByParent[$curr]) {
                if (-not $collected.Contains($childPid)) {
                    [void]$collected.Add($childPid)
                    $queue.Enqueue($childPid)
                }
            }
        }
    }
    return @($collected)
}

function Stop-OwnedProcessTree {
    param($Entry)
    if (-not (Test-OwnedProcessRunning $Entry)) {
        return $false
    }
    $targetPid = [int]$Entry.pid
    $descendants = @(Get-DescendantPids -RootPid $targetPid)
    for ($i = $descendants.Count - 1; $i -ge 0; $i--) {
        Stop-Process -Id $descendants[$i] -Force -ErrorAction SilentlyContinue
    }
    Stop-Process -Id $targetPid -Force -ErrorAction SilentlyContinue
    return $true
}

function Show-TailLogs {
    param([string]$Name, [string]$OutLog, [string]$ErrLog)
    foreach ($logPath in @($ErrLog, $OutLog)) {
        if (Test-Path $logPath) {
            $tailLines = @(Get-Content -Path $logPath -Tail 20 -ErrorAction SilentlyContinue)
            if ($tailLines.Count -gt 0) {
                Write-Host "--- $Name ($(Split-Path $logPath -Leaf)) ---" -ForegroundColor Yellow
                $tailLines | ForEach-Object { Write-Host $_ }
            }
        }
    }
}

function Wait-ForComponentReady {
    param(
        [hashtable]$Def,
        [System.Diagnostics.Process]$Process,
        [int]$TimeoutSeconds = 40
    )
    if ($null -eq $Def.HealthUrl) {
        # Continuous telemetry worker has no HTTP port; confirm it stays alive after DB connect + advisory lock
        $deadline = (Get-Date).AddSeconds(3)
        while ((Get-Date) -lt $deadline) {
            if ($Process.HasExited) {
                return $false
            }
            Start-Sleep -Milliseconds 300
        }
        return (-not $Process.HasExited)
    }
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if ($Process.HasExited) {
            return $false
        }
        if (Test-HttpHealthy -Url $Def.HealthUrl) {
            return $true
        }
        Start-Sleep -Milliseconds 400
    }
    return $false
}

function Show-Usage {
    @"
SentinelFlow Local Development Launcher

Usage:
  .\scripts\dev.ps1 [start]
  .\scripts\dev.ps1 status
  .\scripts\dev.ps1 logs [-Component <name|all>] [-Tail <lines>] [-Follow]
  .\scripts\dev.ps1 stop
  .\scripts\dev.ps1 help

Components:
  identity (8001), core_api (8002), query (8003), worker (8004),
  heavy_compute (8005), continuous_telemetry (no HTTP port),
  gateway (8000), frontend (5173)
"@ | Write-Host
}

function Invoke-Start {
    Invoke-WithLauncherLock {
        $pythonExe = Resolve-PythonExe
        $npmCmd = Resolve-NpmCmd
        if (-not (Test-Path (Join-Path $FrontendDir "node_modules"))) {
            throw "Frontend dependencies are missing. Run 'npm install' in '$FrontendDir' first."
        }

        $existing = @(Read-StateEntries)
        $stillRunning = @($existing | Where-Object { Test-OwnedProcessRunning $_ })
        if ($stillRunning.Count -gt 0) {
            $names = ($stillRunning | ForEach-Object { $_.name }) -join ", "
            throw "SentinelFlow launcher processes are already running ($names). Run '.\scripts\dev.ps1 status' or '.\scripts\dev.ps1 stop' first."
        }

        Import-DotEnvIfPresent
        Ensure-TelemetryDatabaseUrl
        Ensure-ControlSecret -PythonExe $pythonExe
        [Environment]::SetEnvironmentVariable("PYTHONUNBUFFERED", "1", "Process")

        $defs = Get-ComponentDefinitions -PythonExe $pythonExe -NpmCmd $npmCmd

        # Fail fast before starting anything if any required port is already occupied externally
        foreach ($def in $defs) {
            if ($null -ne $def.Port -and (Test-PortListening -Port $def.Port)) {
                throw "Port $($def.Port) required by '$($def.Name)' is already in use by another process."
            }
            if ($null -ne $def.ControlPort -and (Test-PortListening -Port $def.ControlPort)) {
                throw "Control port $($def.ControlPort) required by '$($def.Name)' is already in use by another process."
            }
        }

        if (-not (Test-Path $LogsDir)) {
            New-Item -ItemType Directory -Path $LogsDir -Force | Out-Null
        }

        $startedEntries = New-Object System.Collections.ArrayList
        try {
            foreach ($def in $defs) {
                $outLog = Join-Path $LogsDir "$($def.Name).out.log"
                $errLog = Join-Path $LogsDir "$($def.Name).err.log"
                Remove-Item -Path $outLog, $errLog -Force -ErrorAction SilentlyContinue

                $portDesc = if ($null -ne $def.Port) { "port $($def.Port)" } else { "no HTTP port" }
                Write-Host "[dev] Starting $($def.Name) ($portDesc)..."
                $proc = Start-Process -FilePath $def.Exe `
                    -ArgumentList $def.Args `
                    -WorkingDirectory $def.WorkDir `
                    -RedirectStandardOutput $outLog `
                    -RedirectStandardError $errLog `
                    -WindowStyle Hidden `
                    -PassThru

                $entry = [ordered]@{
                    name         = $def.Name
                    pid          = $proc.Id
                    processName  = $proc.ProcessName
                    port         = $def.Port
                    healthUrl    = $def.HealthUrl
                    startTimeUtc = $proc.StartTime.ToUniversalTime().ToString("o")
                    outLog       = $outLog
                    errLog       = $errLog
                }
                [void]$startedEntries.Add($entry)
                Save-StateEntries -Entries @($startedEntries)

                $ready = Wait-ForComponentReady -Def $def -Process $proc -TimeoutSeconds 40
                if (-not $ready) {
                    Write-Host "[dev] '$($def.Name)' failed startup readiness check." -ForegroundColor Red
                    Show-TailLogs -Name $def.Name -OutLog $outLog -ErrLog $errLog
                    throw "Startup aborted because '$($def.Name)' failed to start cleanly."
                }
                Write-Host "[dev] $($def.Name) ready (pid $($proc.Id))" -ForegroundColor Green

                if ($def.Name -eq "gateway") {
                    # Verify continuous telemetry worker is still alive and actually persisting fresh continuous samples
                    $telemetryEntry = $startedEntries | Where-Object { $_.name -eq "continuous_telemetry" } | Select-Object -First 1
                    $telemetryFresh = $false
                    $deadline = (Get-Date).AddSeconds(12)
                    while ((Get-Date) -lt $deadline) {
                        if (-not (Test-OwnedProcessRunning $telemetryEntry)) {
                            break
                        }
                        if (Test-ContinuousTelemetryFresh -MaxAgeSeconds 20) {
                            $telemetryFresh = $true
                            break
                        }
                        Start-Sleep -Milliseconds 750
                    }
                    if (-not $telemetryFresh) {
                        Write-Host "[dev] 'continuous_telemetry' is not persisting fresh continuous samples." -ForegroundColor Red
                        Show-TailLogs -Name "continuous_telemetry" -OutLog $telemetryEntry.outLog -ErrLog $telemetryEntry.errLog
                        throw "Startup aborted because continuous telemetry failed end-to-end collection verification."
                    }
                    Write-Host "[dev] continuous_telemetry verified collecting live samples" -ForegroundColor Green
                }
            }

            Write-Host ""
            Write-Host "SentinelFlow local environment is running:" -ForegroundColor Cyan
            Write-Host "  Frontend  : http://127.0.0.1:5173"
            Write-Host "  Gateway   : http://127.0.0.1:8000/api/v1/health"
            Write-Host "  Services  : 127.0.0.1:8001-8005"
            Write-Host "  Telemetry : continuous_telemetry active"
            Write-Host "  Logs      : .\scripts\dev.ps1 logs"
            Write-Host "  Stop      : .\scripts\dev.ps1 stop"
        } catch {
            Write-Host "[dev] Cleaning up processes started during failed startup..." -ForegroundColor Yellow
            for ($i = $startedEntries.Count - 1; $i -ge 0; $i--) {
                [void](Stop-OwnedProcessTree -Entry $startedEntries[$i])
            }
            Save-StateEntries -Entries @()
            throw
        }
    }
}

function Invoke-Stop {
    Invoke-WithLauncherLock {
        $entries = @(Read-StateEntries)
        if ($entries.Count -eq 0) {
            Write-Host "[dev] No launcher-managed processes recorded."
            return
        }

        for ($i = $entries.Count - 1; $i -ge 0; $i--) {
            $entry = $entries[$i]
            if (Stop-OwnedProcessTree -Entry $entry) {
                Write-Host "[dev] Stopped $($entry.name) (pid $($entry.pid))"
            } else {
                Write-Host "[dev] $($entry.name) (pid $($entry.pid)) already stopped or not launcher-owned"
            }
        }
        Save-StateEntries -Entries @()
    }
}

function Invoke-Status {
    $entries = @(Read-StateEntries)
    $byName = @{}
    foreach ($entry in $entries) {
        $byName[$entry.name] = $entry
    }

    $expected = @(
        [ordered]@{ Name = "identity";             Port = "8001"; HealthUrl = "http://127.0.0.1:8001/health" },
        [ordered]@{ Name = "core_api";             Port = "8002"; HealthUrl = "http://127.0.0.1:8002/health" },
        [ordered]@{ Name = "query";                Port = "8003"; HealthUrl = "http://127.0.0.1:8003/health" },
        [ordered]@{ Name = "worker";               Port = "8004"; HealthUrl = "http://127.0.0.1:8004/health" },
        [ordered]@{ Name = "heavy_compute";        Port = "8005"; HealthUrl = "http://127.0.0.1:8005/health" },
        [ordered]@{ Name = "continuous_telemetry"; Port = "-";    HealthUrl = $null },
        [ordered]@{ Name = "gateway";              Port = "8000"; HealthUrl = "http://127.0.0.1:8000/api/v1/health" },
        [ordered]@{ Name = "frontend";             Port = "5173"; HealthUrl = "http://127.0.0.1:5173/" }
    )

    $gatewayHealthy = Test-HttpHealthy -Url "http://127.0.0.1:8000/api/v1/health"
    $telemetryFresh = if ($gatewayHealthy) { Test-ContinuousTelemetryFresh -MaxAgeSeconds 20 } else { $false }

    Write-Host ("{0,-21} {1,-8} {2,-6} {3,-14} {4}" -f "COMPONENT", "PID", "PORT", "PROCESS", "HEALTH / DIAGNOSTICS")
    Write-Host ("{0,-21} {1,-8} {2,-6} {3,-14} {4}" -f "---------", "---", "----", "-------", "--------------------")
    foreach ($item in $expected) {
        $entry = $byName[$item.Name]
        $running = Test-OwnedProcessRunning $entry
        $pidText = if ($running) { [string]$entry.pid } else { "-" }
        $procText = if ($running) { "running" } else { "stopped" }

        if ($null -eq $item.HealthUrl) {
            $healthText = if ($running -and $telemetryFresh) {
                "no HTTP port (collecting live continuous samples)"
            } elseif ($running -and $gatewayHealthy) {
                "no HTTP port (running; no recent samples)"
            } elseif ($running) {
                "no HTTP port (running; gateway unreachable)"
            } else {
                "no HTTP port (stopped)"
            }
        } else {
            $healthy = Test-HttpHealthy -Url $item.HealthUrl
            $healthText = if ($healthy) {
                "healthy ($($item.HealthUrl))"
            } elseif ($running) {
                "unhealthy ($($item.HealthUrl))"
            } else {
                "unreachable"
            }
        }
        Write-Host ("{0,-21} {1,-8} {2,-6} {3,-14} {4}" -f $item.Name, $pidText, $item.Port, $procText, $healthText)
    }
}

function Invoke-Logs {
    if (-not (Test-Path $LogsDir)) {
        Write-Host "[dev] No logs directory found at '$LogsDir'. Start the environment first."
        return
    }
    $targets = if ($Component -eq "all") {
        $AllComponentNames
    } elseif ($AllComponentNames -contains $Component) {
        @($Component)
    } else {
        throw "Unknown component '$Component'. Valid values: all, $($AllComponentNames -join ', ')."
    }

    if ($Follow) {
        if ($targets.Count -ne 1) {
            throw "Specify -Component <name> when using -Follow (for example: .\scripts\dev.ps1 logs -Component gateway -Follow)."
        }
        $outLog = Join-Path $LogsDir "$($targets[0]).out.log"
        $errLog = Join-Path $LogsDir "$($targets[0]).err.log"
        $watchFile = if ((Test-Path $outLog) -and ((Get-Item $outLog).Length -gt 0 -or -not (Test-Path $errLog))) { $outLog } else { $errLog }
        if (-not (Test-Path $watchFile)) {
            throw "No log file found for '$($targets[0])'."
        }
        Write-Host "[dev] Following $watchFile (Ctrl+C to stop)..."
        Get-Content -Path $watchFile -Tail $Tail -Wait
        return
    }

    foreach ($name in $targets) {
        foreach ($suffix in @("out", "err")) {
            $path = Join-Path $LogsDir "$name.$suffix.log"
            if (Test-Path $path) {
                $lines = @(Get-Content -Path $path -Tail $Tail -ErrorAction SilentlyContinue)
                if ($lines.Count -gt 0) {
                    Write-Host "=== $name ($suffix) ===" -ForegroundColor Cyan
                    $lines | ForEach-Object { Write-Host $_ }
                }
            }
        }
    }
}

switch ($Command) {
    "help"   { Show-Usage }
    "start"  { Invoke-Start }
    "stop"   { Invoke-Stop }
    "status" { Invoke-Status }
    "logs"   { Invoke-Logs }
}
