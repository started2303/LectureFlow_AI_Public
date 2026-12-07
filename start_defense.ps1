param([switch]$NoBrowser)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'LectureFlow Python environment was not found in .venv.'
}
$mutex = [Threading.Mutex]::new($false, 'Local\LectureFlowAI-UniversityDefense')
$ownsMutex = $false
$server = $null
try {
    try { $ownsMutex = $mutex.WaitOne(0) }
    catch [Threading.AbandonedMutexException] { $ownsMutex = $true }
    if (-not $ownsMutex) { throw 'The defense server is already starting or running. Use its printed URL.' }

    & $python (Join-Path $root 'scripts\prepare_defense_demo.py')
    if ($LASTEXITCODE -ne 0) { throw 'Could not prepare the saved demo projects.' }
    $env:DATA_DIR = Join-Path $root 'data\quality\defense-demo\data'
    $env:AUTOMATIC_CLEANUP = 'false'
    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
    $listener.Start()
    try { $port = $listener.LocalEndpoint.Port }
    finally { $listener.Stop() }
    $env:PORT = "$port"
    $output = Join-Path $env:DATA_DIR 'server.stdout.log'
    $errors = Join-Path $env:DATA_DIR 'server.stderr.log'
    $server = Start-Process -FilePath $python -WorkingDirectory $root -WindowStyle Hidden -PassThru `
        -ArgumentList '-m','uvicorn','app.main:app','--host','127.0.0.1','--port',"$port",'--workers','1' `
        -RedirectStandardOutput $output -RedirectStandardError $errors
    $base = "http://127.0.0.1:$port"
    $job = '4241de8b-cdfc-40a2-9eef-39be9c49bae8'
    $ready = $false
    for ($i = 0; $i -lt 60 -and -not $server.HasExited; $i++) {
        try {
            $status = Invoke-RestMethod -Uri "$base/api/jobs/$job" -TimeoutSec 1
            if ($status.id -eq $job -and $status.status -eq 'draft') { $ready = $true; break }
        } catch { Start-Sleep -Milliseconds 250 }
    }
    if (-not $ready) { throw "The defense server did not become ready. See $errors" }
    $url = "$base/workspace?job=$job"
    Write-Host "Matrix lecture (DRAFT): $url"
    Write-Host "$base/workspace?job=e89357e1-56aa-4e5a-8371-aa3e84d81f60"
    Write-Host 'Press Ctrl+C to stop the defense server.'
    if (-not $NoBrowser) { Start-Process $url }
    while (-not $server.WaitForExit(500)) {}
    if ($server.ExitCode -ne 0) { throw "The defense server exited. See $errors" }
} finally {
    if ($server -and -not $server.HasExited) { Stop-Process -Id $server.Id }
    if ($ownsMutex) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
