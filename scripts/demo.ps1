<#
.SYNOPSIS
    Run the PragMattie PMO demo on local MySQL in Docker (item 10.1).

.DESCRIPTION
    up     Build and start the stack with the agents (docker compose --profile agents up -d
           --build), then wait for the database's healthcheck.
    reset  Say what a reset would do. With -Apply, reset the demo portfolio, re-import
           PragMattie Sync and rotate the demo users' passwords into .demo\passwords.txt
           (git-ignored), stopping the orchestrator for the reset and starting it again after.
           Refused unless APP_ENV is dev, the database is local and TLS is off.
    check  The pre-demo check: one line per check; exits 1 if any fails.
    down   Stop the stack (the database volume is kept).

    Each Python command runs inside the api container with docker compose exec. The script
    works from the repository root, wherever it is called from.

.EXAMPLE
    .\scripts\demo.ps1 up
    .\scripts\demo.ps1 reset -Apply
    .\scripts\demo.ps1 check
#>
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [ValidateSet('up', 'reset', 'check', 'down')]
    [string]$Command,

    [switch]$Apply,

    [int]$TimeoutSeconds = 180
)

$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)

function Wait-Database {
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        $id = docker compose ps -q db
        if ($id) {
            $health = docker inspect --format '{{.State.Health.Status}}' $id
            if ($health -eq 'healthy') {
                Write-Host 'The database is healthy.'
                return
            }
        }
        Start-Sleep -Seconds 3
    }
    throw "The database was not healthy after $TimeoutSeconds seconds (docker compose logs db)."
}

switch ($Command) {
    'up' {
        # Made before the api container starts, so Docker mounts this folder, not a new one.
        New-Item -ItemType Directory -Force -Path '.demo' | Out-Null
        docker compose --profile agents up -d --build
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        Wait-Database
    }
    'reset' {
        # The api service mounts .\.demo at /app/.demo, so the file lands here, git-ignored.
        New-Item -ItemType Directory -Force -Path '.demo' | Out-Null
        $arguments = @('compose', 'exec', 'api', 'python', '-m', 'app.demo', 'reset',
            '--password-file', '/app/.demo/passwords.txt')
        if (-not $Apply) {
            # The dry run changes nothing, so the orchestrator is left as it is.
            docker @arguments
            exit $LASTEXITCODE
        }
        $arguments += '--apply'
        # A pass running during the reset would race it: stop the orchestrator if it is
        # running, and start it again afterwards, even if the reset fails.
        $wasRunning = [bool](docker compose ps --status running -q orchestrator)
        if ($wasRunning) {
            docker compose stop orchestrator
            if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        }
        $code = 1
        try {
            docker @arguments
            $code = $LASTEXITCODE
            if ($code -eq 0) {
                Write-Host 'The demo users'' passwords are in .demo\passwords.txt (git-ignored).'
            }
        }
        finally {
            if ($wasRunning) { docker compose start orchestrator }
        }
        exit $code
    }
    'check' {
        docker compose exec api python -m app.demo check `
            --api-url http://localhost:8000 --web-url http://web:5173
        exit $LASTEXITCODE
    }
    'down' {
        docker compose --profile agents down
        exit $LASTEXITCODE
    }
}
