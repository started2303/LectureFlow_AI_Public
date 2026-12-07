$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path $PSScriptRoot -Parent
$toolRoot = Join-Path $projectRoot '.runtime\ui-tests'
New-Item -ItemType Directory -Force -Path $toolRoot | Out-Null
$checksums = (Invoke-WebRequest 'https://nodejs.org/dist/latest-v22.x/SHASUMS256.txt' -UseBasicParsing).Content
$entry = ($checksums -split "`n" | Where-Object { $_ -match ' node-v22\.[0-9]+\.[0-9]+-win-x64\.zip$' } | Select-Object -First 1).Trim()
if (-not $entry) { throw 'Official Node archive not found' }
$expectedHash, $archiveName = $entry -split '\s+', 2
$archive = Join-Path $toolRoot $archiveName
$nodeDirectory = Join-Path $toolRoot ($archiveName -replace '\.zip$', '')
if (-not (Test-Path (Join-Path $nodeDirectory 'node.exe'))) {
    Invoke-WebRequest ("https://nodejs.org/dist/latest-v22.x/" + $archiveName) -OutFile $archive -UseBasicParsing
    if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $expectedHash) { throw 'Node SHA256 mismatch' }
    Expand-Archive -LiteralPath $archive -DestinationPath $toolRoot -Force
}
$env:PATH = $nodeDirectory + ';' + $env:PATH
& (Join-Path $nodeDirectory 'npm.cmd') install --prefix $toolRoot --ignore-scripts --no-audit --no-fund jsdom@26.1.0
if ($LASTEXITCODE -ne 0) { throw 'DOM test dependency installation failed' }
Write-Output (Join-Path $nodeDirectory 'node.exe')
