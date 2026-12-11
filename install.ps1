$ErrorActionPreference = 'Stop'

$projectRoot = $PSScriptRoot

python -m pip install -r (Join-Path $projectRoot 'requirements.txt')
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

npm ci --prefix (Join-Path $projectRoot 'frontend')
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

Write-Output 'Python and frontend dependencies are installed.'
