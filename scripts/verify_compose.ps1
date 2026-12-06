$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false

$root = Split-Path -Parent $PSScriptRoot
$project = 'careerlens-check-' + [Guid]::NewGuid().ToString('N').Substring(0, 12)
$composeOptions = @(
    'compose', '--project-name', $project, '--project-directory', $root,
    '--env-file', (Join-Path $root '.env.example'),
    '--file', (Join-Path $root 'compose.yaml')
)

function Invoke-Compose {
    & docker @composeOptions @args
    if ($LASTEXITCODE -ne 0) {
        throw "Docker Compose failed (exit ${LASTEXITCODE}): $args"
    }
}

function Wait-ForCareerLens([string]$BaseUrl) {
    $deadline = (Get-Date).AddSeconds(60)
    while ((Get-Date) -lt $deadline) {
        try {
            $health = Invoke-RestMethod "$BaseUrl/api/v1/health" -TimeoutSec 5
            if ($health.status -eq 'ok' -and $health.database -eq 'ok') { return }
        } catch {
            # Migrations and HTTP startup may still be in progress.
        }
        Start-Sleep -Seconds 2
    }
    throw "CareerLens API or database is unavailable at $BaseUrl."
}

function Get-AppUrl {
    $binding = Invoke-Compose port app 8000
    if ($binding -notmatch '^127\.0\.0\.1:[1-9][0-9]*$') {
        throw "Unexpected host binding: $binding"
    }
    return "http://$binding"
}

Get-Command docker -ErrorAction Stop | Out-Null
Invoke-Compose version
$previousPort = $env:APP_PORT
$env:APP_PORT = '0'
try {
    Invoke-Compose up -d --build --wait --wait-timeout 120
    $baseUrl = Get-AppUrl
    Wait-ForCareerLens $baseUrl
    if ((Invoke-WebRequest $baseUrl -UseBasicParsing -TimeoutSec 10).Content -notmatch 'CareerLens') {
        throw 'CareerLens browser page was not served.'
    }

    Invoke-Compose exec -T app careerlens-import data/vacancies.sample.csv
    $count = (Invoke-RestMethod "$baseUrl/api/v1/vacancies" -TimeoutSec 10).total
    if ($count -lt 1) { throw 'No vacancies were imported.' }

    Invoke-Compose stop
    Invoke-Compose up -d --wait --wait-timeout 120
    $baseUrl = Get-AppUrl
    Wait-ForCareerLens $baseUrl
    if ((Invoke-RestMethod "$baseUrl/api/v1/vacancies" -TimeoutSec 10).total -ne $count) {
        throw 'Vacancies did not survive the restart.'
    }
    Write-Host "Verified Compose startup, browser page, PostgreSQL, demo import and restart ($count vacancies)."
} catch {
    & docker @composeOptions logs --tail 60
    throw
} finally {
    try {
        Invoke-Compose down --volumes
    } finally {
        $env:APP_PORT = $previousPort
    }
}
