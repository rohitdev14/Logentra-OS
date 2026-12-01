param(
    [Parameter(Mandatory)][string]$Installer,
    [Parameter(Mandatory)][string]$Version
)

$ErrorActionPreference = 'Stop'
$installerPath = (Resolve-Path $Installer).Path
$installDir = Join-Path $env:LOCALAPPDATA 'Programs\Logentra'
$dataDir = Join-Path $env:LOCALAPPDATA 'Logentra'
$database = Join-Path $dataDir 'logentra.db'
$exe = Join-Path $installDir 'Logentra.exe'
$logs = Join-Path (Get-Location) 'windows-smoke-logs'
$processes = [System.Collections.Generic.List[System.Diagnostics.Process]]::new()

if ((Test-Path $installDir) -or (Test-Path $dataDir)) {
    throw 'Smoke test requires a fresh user install and data directory.'
}
New-Item -Path $logs -ItemType Directory -Force | Out-Null
$emptyInput = Join-Path $logs 'stdin.txt'
New-Item -ItemType File -Path $emptyInput -Force | Out-Null

function Install-Logentra([string]$LogName) {
    $log = Join-Path $logs $LogName
    $install = Start-Process -FilePath $installerPath -Wait -PassThru -ArgumentList @(
        '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "/LOG=`"$log`""
    )
    if ($install.ExitCode -ne 0) { throw "Installer exited with $($install.ExitCode)." }
    if (-not (Test-Path $exe)) { throw "Missing executable: $exe" }
}

function Start-Logentra([string]$Name, [switch]$Demo) {
    $arguments = @('--no-browser')
    if ($Demo) { $arguments += '--demo' }
    $process = Start-Process -FilePath $exe -ArgumentList $arguments -PassThru `
        -RedirectStandardInput $emptyInput `
        -RedirectStandardOutput (Join-Path $logs "$Name.out") `
        -RedirectStandardError (Join-Path $logs "$Name.err")
    $processes.Add($process)
    return $process
}

function Stop-Logentra($Process) {
    $Process.Refresh()
    if ($Process.HasExited) { return }
    if ($Process.CloseMainWindow() -and $Process.WaitForExit(5000)) { return }
    Stop-Process -Id $Process.Id -ErrorAction SilentlyContinue
    if (-not $Process.WaitForExit(10000)) { throw "Could not stop Logentra PID $($Process.Id)." }
}

function Wait-Health($Process, [int[]]$Ports, [bool]$Demo) {
    $deadline = [DateTime]::UtcNow.AddSeconds(90)
    do {
        $Process.Refresh()
        if ($Process.HasExited) { throw "Logentra exited before readiness: $($Process.ExitCode)." }
        foreach ($port in $Ports) {
            $url = "http://127.0.0.1:$port"
            try {
                $health = Invoke-RestMethod "$url/api/health" -TimeoutSec 2
            } catch {
                continue
            }
            if ($health.ok -ne $true -or $health.product -ne 'Logentra OS' -or
                $health.backend -ne 'sqlite' -or $health.version -ne $Version -or
                $health.demo -isnot [bool] -or $health.demo -ne $Demo) {
                throw "Unexpected health response on port ${port}: $($health | ConvertTo-Json -Compress)"
            }
            return $url
        }
        Start-Sleep -Milliseconds 350
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "Logentra did not become healthy on ports $($Ports -join ', ')."
}

function Assert-Equipment([string]$Url) {
    $equipment = Invoke-RestMethod "$Url/api/equipment/eq_smoke" -TimeoutSec 5
    if ($equipment.id -ne 'eq_smoke' -or $equipment.values.fld_tag -ne 'P-101') {
        throw 'The P-101 equipment item did not survive.'
    }
}

try {
    Install-Logentra 'install.log'
    $registration = Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*' |
        Where-Object { $_.DisplayName -like 'Logentra OS*' }
    if (-not (Select-String -Path (Join-Path $logs 'install.log') `
            -Pattern 'Administrative install mode: No' -SimpleMatch -Quiet)) {
        throw 'Installer did not report per-user install mode.'
    }
    if (-not $registration) { throw 'Missing per-user uninstall registration in HKCU.' }

    $normal = Start-Logentra 'normal'
    $url = Wait-Health $normal @(8787) $false
    if (-not (Test-Path $database) -or -not (Test-Path (Join-Path $dataDir 'attachments'))) {
        throw 'SQLite database or attachments directory missing from the per-user data directory.'
    }
    if (Get-ChildItem $installDir -Filter '*.db' -Recurse -File) {
        throw 'Unexpected database inside the install directory.'
    }
    if (Get-ChildItem (Join-Path $installDir '_internal\migrations') -Filter '*.pyc' -Recurse -File) {
        throw 'Migration startup wrote bytecode inside the install directory.'
    }

    $item = @{ id = 'eq_smoke'; values = @{ fld_tag = 'P-101'; fld_category = 'Pump' } }
    Invoke-RestMethod "$url/api/equipment" -Method Post -ContentType 'application/json' `
        -Body ($item | ConvertTo-Json) -TimeoutSec 5 | Out-Null
    $second = Start-Logentra 'second'
    if (-not $second.WaitForExit(20000) -or $second.ExitCode -ne 0 -or
        -not (Select-String -Path (Join-Path $logs 'second.out') -Pattern "$url/" -SimpleMatch -Quiet)) {
        throw 'A second normal launcher did not return the running instance.'
    }
    Stop-Logentra $normal

    $normal = Start-Logentra 'restart'
    $url = Wait-Health $normal @(8787) $false
    Assert-Equipment $url
    Stop-Logentra $normal

    Install-Logentra 'upgrade.log'
    $normal = Start-Logentra 'upgrade'
    $url = Wait-Health $normal @(8787) $false
    Assert-Equipment $url
    Stop-Logentra $normal

    $hash = (Get-FileHash $database -Algorithm SHA256).Hash
    $mtime = (Get-Item $database).LastWriteTimeUtc
    $demo = Start-Logentra 'demo' -Demo
    $demoUrl = Wait-Health $demo (8797..8806) $true
    $bootstrap = Invoke-RestMethod "$demoUrl/api/bootstrap" -TimeoutSec 5
    if (-not $bootstrap.meta.demo -or -not ($bootstrap.equipment | Where-Object { $_.tag -eq 'P-101' })) {
        throw 'Demo did not seed the fictional P-101 equipment.'
    }
    Stop-Logentra $demo
    if ((Get-FileHash $database -Algorithm SHA256).Hash -ne $hash -or
        (Get-Item $database).LastWriteTimeUtc -ne $mtime) {
        throw 'Demo modified the real SQLite database.'
    }

    $uninstaller = Get-ChildItem $installDir -Filter 'unins*.exe' -File | Select-Object -First 1
    if (-not $uninstaller) { throw 'Uninstaller is missing.' }
    $removed = Start-Process $uninstaller.FullName -Wait -PassThru -ArgumentList @(
        '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART'
    )
    if ($removed.ExitCode -ne 0) { throw "Uninstaller exited with $($removed.ExitCode)." }
    $deadline = [DateTime]::UtcNow.AddSeconds(15)
    while ((Test-Path $installDir) -and [DateTime]::UtcNow -lt $deadline) {
        Start-Sleep -Milliseconds 250
    }
    if ((Test-Path $installDir) -or -not (Test-Path $database)) {
        throw 'Silent uninstall must remove the install directory and retain the database.'
    }
    Write-Host 'Windows install, single instance, restart, upgrade, demo and uninstall smoke passed.'
} catch {
    Get-ChildItem $logs -File | ForEach-Object {
        Write-Host "=== $($_.Name) ==="
        Get-Content $_.FullName
    }
    throw
} finally {
    foreach ($process in $processes) { Stop-Logentra $process }
}
