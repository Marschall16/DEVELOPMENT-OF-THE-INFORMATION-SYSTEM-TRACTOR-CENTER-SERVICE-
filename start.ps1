$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$pythonPath = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path $pythonPath)) {
    py -3.13 -m venv .venv
    & $pythonPath -m pip install -r requirements.txt
}
& $pythonPath manage.py migrate
if ($LASTEXITCODE -ne 0) { throw 'Migration failed' }
& $pythonPath manage.py seed_demo
& $pythonPath manage.py collectstatic --noinput
if ($LASTEXITCODE -ne 0) { throw 'Static collection failed' }
Write-Host 'Open http://127.0.0.1:8765/ . Demo credentials: demo-access.txt'
& $pythonPath -m waitress --listen=127.0.0.1:8765 config.wsgi:application
