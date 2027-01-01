# Run the same checks as CI.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

function Invoke-Step {
    param([scriptblock] $Step)
    & $Step
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}

Invoke-Step { ruff check . }
Invoke-Step { ruff format --check . }
Invoke-Step { mypy }
Invoke-Step { python -m pytest --cov=kirasync_bot --cov-report=term-missing --cov-fail-under=90 }
Invoke-Step { python -m pip_audit --strict . }
Invoke-Step { mkdocs build --strict }
