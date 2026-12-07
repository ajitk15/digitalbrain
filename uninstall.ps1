param(
    # Skip the typed confirmation, for a script that has already decided.
    [switch]$Yes,
    # Keep .runtime/secrets: the AI provider key the setup asked for, the
    # signing key and the generated service passwords. Everything they unlock is
    # removed anyway; keeping them only saves typing the AI key again.
    [switch]$KeepSecrets,
    # Leave Docker alone: its containers and their data volumes stay. Needed only
    # when Docker is installed but not running and you do not want to start it.
    [switch]$SkipDocker,
    # After removing everything, run start-all.ps1 -Install: a fresh install
    # from this same checkout. -Demo, -NoDocker and -Port are passed on to it.
    [switch]$Reinstall,
    [switch]$Demo,
    [switch]$NoDocker,
    [ValidateRange(1024,65535)][int]$Port = 8000
)
. (Join-Path $PSScriptRoot 'scripts/runtime-common.ps1')

# What this checkout made for itself. The code, git, the connector credential
# folder named in config/local.toml (outside the project) and uv itself are never
# touched. .runtime/uv-cache is only downloaded packages, kept so a reinstall
# does not download them all again.
$Generated = @(
    '.venv',
    'staticfiles',
    'config/local.toml',
    'config/local.runtime.toml',
    'config/local.nodocker.toml',
    '.env'
)
$KeptInRuntime = @('uv-cache', 'lifecycle.lock')
if ($KeepSecrets) { $KeptInRuntime += 'secrets' }
$Compose = @('compose', '-f', 'docker-compose.dev.yaml', '-p', 'digitalbrain-dev')

function Test-DockerRunning {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { return $null }
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    & docker info *> $null
    $running = ($LASTEXITCODE -eq 0)
    $ErrorActionPreference = $previous
    return $running
}

function Invoke-Docker([string[]]$Arguments) {
    # Compose reports progress on stderr; only the exit code counts.
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & docker @Arguments 2>&1 | ForEach-Object { "$_" }
        if ($LASTEXITCODE -ne 0) { throw "docker $($Arguments -join ' ') failed (exit $LASTEXITCODE)." }
    } finally {
        $ErrorActionPreference = $previous
    }
}

Push-Location $ProjectRoot
$operationLock = Lock-Lifecycle
try {
    $docker = if ($SkipDocker) { $null } else { Test-DockerRunning }
    if ($docker -eq $false) {
        # A data volume left behind keeps the old database and its old password,
        # which a fresh install's new password would then fail to open.
        throw 'Docker is installed but not running. Start Docker Desktop so its containers and data can be removed too, or pass -SkipDocker to leave them.'
    }

    Write-Output 'This removes everything this checkout has made, so it starts again as a first run:'
    Write-Output '  - the running server, if any'
    if ($docker) { Write-Output '  - the digitalbrain-dev containers and their volumes (PostgreSQL data, Redis, ClamAV signatures, the dev CA)' }
    Write-Output '  - .runtime: the SQLite database, uploaded originals, logs, and the scorecard cache'
    if ($KeepSecrets) {
        Write-Output '    (keeping .runtime/secrets and the package download cache)'
    } else {
        Write-Output '    including .runtime/secrets: the AI key, signing key and passwords (keeping only the package download cache)'
    }
    Write-Output "  - $($Generated -join ', ')"
    Write-Output 'Kept: the code, git, and the connector credential folder outside the project.'
    Write-Output ''
    if (-not $Yes) {
        $answer = (Read-Host 'Every application, document, user and conversation here will be gone. Type UNINSTALL to continue').Trim()
        if ($answer -cne 'UNINSTALL') {
            Write-Output 'Nothing was removed.'
            return
        }
    }

    if (Test-Path -LiteralPath $StateFile) {
        $state = Get-Content -LiteralPath $StateFile -Raw | ConvertFrom-Json
        if ($null -ne (Get-OwnedProcess $state)) {
            Stop-OwnedProcess $state
            Write-Output 'Stopped the server.'
        }
    }
    if ($docker) {
        # Before the files go: the compose file mounts files from .runtime.
        Invoke-Docker ($Compose + @('down', '--volumes', '--remove-orphans'))
        Write-Output 'Removed the Docker containers and volumes.'
    }
    foreach ($path in $Generated) {
        $full = Join-Path $ProjectRoot $path
        if (Test-Path -LiteralPath $full) {
            Remove-Item -LiteralPath $full -Recurse -Force
            Write-Output "Removed $path"
        }
    }
    if (Test-Path -LiteralPath $RuntimeDirectory) {
        foreach ($item in Get-ChildItem -LiteralPath $RuntimeDirectory -Force) {
            if ($KeptInRuntime -contains $item.Name) { continue }
            Remove-Item -LiteralPath $item.FullName -Recurse -Force
        }
        Write-Output 'Emptied .runtime'
    }
} finally {
    $operationLock.Dispose()
    Pop-Location
}

Write-Output ''
if ($Reinstall) {
    Write-Output 'Installing fresh.'
    $options = @{ Install = $true; Port = $Port }
    if ($Demo) { $options.Demo = $true }
    if ($NoDocker) { $options.NoDocker = $true }
    & (Join-Path $PSScriptRoot 'start-all.ps1') @options
} else {
    Write-Output 'Uninstalled. For a fresh install run: start-all.cmd -Install   (add -Demo for the CarePath demo)'
}
