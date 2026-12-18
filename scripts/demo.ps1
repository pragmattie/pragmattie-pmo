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

# 'Stop' is for the PowerShell cmdlets. Docker calls go through Invoke-Docker instead: Windows
# PowerShell 5.1 wraps a native command's stderr (Docker's normal progress lines) as error
# records, which 'Stop' would make fatal. A docker call is judged by its exit code alone.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)

# Runs docker with its arguments; its output still reaches the console (or the caller, when
# captured). Read $LASTEXITCODE afterwards.
function Invoke-Docker {
    $ErrorActionPreference = 'Continue'
    & docker @args
}

# Says which docker command failed, and with which exit code.
function Write-DockerFailure([string[]]$Arguments, [int]$Code) {
    Write-Host "demo.ps1: 'docker $($Arguments -join ' ')' failed with exit code $Code."
}

# Runs a docker command; if it fails, says which and exits the script with its code.
function Invoke-DockerChecked {
    Invoke-Docker @args
    $code = $LASTEXITCODE
    if ($code -ne 0) {
        Write-DockerFailure $args $code
        exit $code
    }
}

function Wait-Database {
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        # A failed docker call here means "not healthy yet": try again until the deadline.
        $id = Invoke-Docker compose ps -q db
        if ($LASTEXITCODE -eq 0 -and $id) {
            $health = Invoke-Docker inspect --format '{{.State.Health.Status}}' $id
            if ($LASTEXITCODE -eq 0 -and $health -eq 'healthy') {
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
        Invoke-DockerChecked compose --profile agents up -d --build
        Wait-Database
    }
    'reset' {
        # The api service mounts .\.demo at /app/.demo, so the file lands here, git-ignored.
        New-Item -ItemType Directory -Force -Path '.demo' | Out-Null
        $arguments = @('compose', 'exec', 'api', 'python', '-m', 'app.demo', 'reset',
            '--password-file', '/app/.demo/passwords.txt')
        if (-not $Apply) {
            # The dry run changes nothing, so the orchestrator is left as it is.
            Invoke-DockerChecked @arguments
            exit 0
        }
        $arguments += '--apply'
        # A pass running during the reset would race it: stop the orchestrator if it is
        # running, and start it again afterwards, even if the reset fails.
        $running = Invoke-DockerChecked compose ps --status running -q orchestrator
        $wasRunning = [bool]$running
        if ($wasRunning) {
            Invoke-DockerChecked compose stop orchestrator
        }
        $code = 1
        try {
            Invoke-Docker @arguments
            $code = $LASTEXITCODE
            if ($code -eq 0) {
                Write-Host 'The demo users'' passwords are in .demo\passwords.txt (git-ignored).'
            }
            else {
                Write-DockerFailure $arguments $code
            }
        }
        finally {
            if ($wasRunning) {
                Invoke-Docker compose start orchestrator
                $startCode = $LASTEXITCODE
                if ($startCode -ne 0) {
                    Write-DockerFailure @('compose', 'start', 'orchestrator') $startCode
                    Write-Host 'demo.ps1: the orchestrator was not restarted; start it by hand.'
                    if ($code -eq 0) { $code = $startCode }
                }
            }
        }
        exit $code
    }
    'check' {
        Invoke-DockerChecked compose exec api python -m app.demo check `
            --api-url http://localhost:8000 --web-url http://web:5173
        exit 0
    }
    'down' {
        Invoke-DockerChecked compose --profile agents down
        exit 0
    }
}
