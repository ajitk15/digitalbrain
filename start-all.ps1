param(
    [ValidateRange(1024,65535)][int]$Port = 8000,
    # First-run setup for a machine that has never run this project: install uv
    # (or fall back to pip), build the virtual environment, create the initial
    # platform administrator, and choose an AI provider. An ordinary start keeps
    # an existing environment up to date but never downloads a toolchain, so what
    # a normal run does stays predictable.
    [switch]$Install,
    # Re-run only the AI provider question, without touching anything else.
    [switch]$ConfigureAI,
    # Build the CarePath demonstration before the server starts: both
    # applications, their sources and connectors, then import, convert and
    # publish. It asks whether to build with AI (paid) and says where the Jira
    # and ServiceNow credential files go and whether each is there. Safe to
    # repeat - it reports what already exists. See scripts/rebuild_demo.py.
    [switch]$Demo,
    # Start without Docker even when it is running: SQLite, no Redis (so
    # waitress), no virus scanner. Chosen on its own when Docker is missing or
    # not running.
    [switch]$NoDocker,
    # Switch this machine between demo and enterprise settings and start with
    # them, restarting the server if it is running. It rewrites the settings in
    # config/local.toml and keeps what each one was, so demo brings them back.
    # Without it a start changes none of them.
    [ValidateSet('demo','enterprise')][string]$Mode,
    # Do not open a browser when it is ready. A start whose output is redirected
    # (a script, a scheduled task) never opens one.
    [switch]$NoBrowser
)
. (Join-Path $PSScriptRoot 'scripts/runtime-common.ps1')
. (Join-Path $PSScriptRoot 'scripts/environment.ps1')

function Get-AdminState {
    # Anything this writes to stderr is diagnostic, not a reason to stop: the
    # answer is simply 'unknown'. Windows PowerShell would otherwise turn that
    # output into a terminating error under $ErrorActionPreference = 'Stop'.
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $global:LASTEXITCODE = 0
        $state = (& $PythonExecutable 'scripts/admin_status.py' 2>$null | Select-Object -Last 1)
        if ($LASTEXITCODE -ne 0) { return 'unknown' }
        return "$state".Trim()
    } catch {
        return 'unknown'
    } finally {
        $ErrorActionPreference = $previous
    }
}

function Invoke-Docker([string[]]$Arguments) {
    # Compose reports progress on stderr, which Windows PowerShell turns into a
    # terminating error when the output is redirected. Only the exit code counts.
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & docker @Arguments 2>&1 | ForEach-Object { "$_" }
        if ($LASTEXITCODE -ne 0) { throw "docker $($Arguments -join ' ') failed (exit $LASTEXITCODE)." }
    } finally {
        $ErrorActionPreference = $previous
    }
}

#: Offered when the person just presses Enter at the sign-in prompt.
$DefaultAdministrator = 'siteadmin@db.com'

function Install-Administrator {
    if ((Get-AdminState) -eq 'present') {
        Write-Output 'A platform administrator already exists; nothing to install.'
        Write-Output 'Bootstrap stays disabled once one exists - it cannot elevate or reset an account.'
        return
    }
    $envFile = Join-Path $ProjectRoot '.env'
    $identity = ''
    if (Test-Path -LiteralPath $envFile) {
        foreach ($line in Get-Content -LiteralPath $envFile) {
            $entry = $line.Trim()
            if (-not $entry -or $entry.StartsWith('#')) { continue }
            $parts = $entry -split '=', 2
            if ($parts[0].Trim() -eq 'SITE_ADMIN_USER_ID') {
                $identity = $parts[1].Trim().Trim('"', "'")
            }
        }
    }
    if (-not $identity) {
        # Offered, not imposed: pressing Enter is the common case and should not
        # require inventing an identifier before the project has ever started.
        $identity = (Read-Host "Administrator sign-in ID [$DefaultAdministrator]").Trim()
        if (-not $identity) { $identity = $DefaultAdministrator }
        # .env may legally hold this one key and nothing else, so writing the
        # whole file is not data loss - but only do it when the key is absent.
        Set-Content -LiteralPath $envFile -Encoding utf8 -Value @(
            '# Optional bootstrap identity only. Set this to your chosen sign-in user ID.',
            '# No passwords, API keys, connection strings, or other settings belong here.',
            "SITE_ADMIN_USER_ID=$identity"
        )
        Write-Output "Wrote .env with SITE_ADMIN_USER_ID=$identity"
    }
    Write-Output ''
    Write-Output "Choose a password for $identity. It is read hidden and never stored"
    Write-Output 'in a file, an argument or this window''s history.'
    # bootstrap_admin prompts for the password itself and reads it hidden, so it
    # never reaches a file, an argument or this console's history.
    & $PythonExecutable 'manage.py' 'bootstrap_admin'
    if ($LASTEXITCODE -ne 0) {
        throw 'Administrator setup did not complete. Nothing was started.'
    }
}
function Show-Ready([int]$ReadyPort) {
    # The last thing a start does, and only once the site answers. Returns what the
    # window should do: 0 close, 3 stay, because something on it has to be read.
    $address = "http://127.0.0.1:$ReadyPort"
    if ((Get-AdminState) -eq 'missing') {
        Write-Host ''
        Write-Host 'Nobody can sign in yet: this copy has no administrator account.'
        Write-Host 'Create one with these two commands, in this order:'
        Write-Host ''
        Write-Host '    stop-all.cmd'
        Write-Host '    start-all.cmd -Install'
        Write-Host ''
        return 3
    }
    if ($NoBrowser -or -not (Test-BrowserWanted)) { return 0 }
    if (Open-Browser $address) { return 0 }
    return 3
}

# Before anything is stopped or written: these two cannot do what they say.
$modeArguments = @()
if ($Mode) {
    if ($env:DIGITAL_BRAIN_CONFIG) {
        throw "-Mode changes config/local.toml, but DIGITAL_BRAIN_CONFIG names $env:DIGITAL_BRAIN_CONFIG."
    }
    if ($Demo -and $Mode -eq 'enterprise') {
        throw '-Demo builds the demonstration, which needs demo settings. Use -Demo -Mode demo, or -Mode enterprise alone.'
    }
    $modeArguments = @('--mode', $Mode)
}
# Read in finally, which also runs when this stops before choosing one: unset, it
# failed there under strict mode and hid the message that mattered.
$localConfig = $null
$operationLock = Lock-Lifecycle
Push-Location $ProjectRoot
try {
    if (Test-Path -LiteralPath $StateFile) {
        $state = Get-Content -LiteralPath $StateFile -Raw | ConvertFrom-Json
        $existing = Get-OwnedProcess $state
        if ($null -ne $existing) {
            if (-not $Mode) {
                Write-Output "Digital Brain is already running at http://127.0.0.1:$($state.Port)"
                if (-not (Wait-Ready -Port ([int]$state.Port) -Seconds 15 -Process $existing)) {
                    throw 'It is running but does not answer, so no browser was opened. Run  stop-all.cmd  then  start-all.cmd  to restart it. Your data is kept.'
                }
                exit (Show-Ready ([int]$state.Port))
            }
            # A running server reads its settings once, as it starts.
            Write-Output "Restarting Digital Brain with $Mode settings."
            if (-not $PSBoundParameters.ContainsKey('Port')) { $Port = [int]$state.Port }
            Stop-OwnedProcess $state
        }
        Remove-Item -LiteralPath $StateFile
    }
    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, $Port)
    try { $listener.Start() } catch { throw (Get-PortProblem $Port) }
    finally { $listener.Stop() }
    # A run with no virtual environment is not the "ordinary start" that is meant
    # to stay predictable - it is a first run, and the only thing it can do is
    # fail. Windows ships with LocalMachine set to Restricted, so the advice to
    # "run ./start-all.ps1 -Install" named a command the machine refuses to
    # execute; the person is then stuck with no working path at all. Detecting
    # the state removes the dead end, so double-clicking start-all.cmd on a new
    # laptop sets the project up instead of explaining why it cannot.
    if (-not $Install -and -not (Test-Path -LiteralPath $PythonExecutable)) {
        Write-Output 'No virtual environment here yet, so this is a first run.'
        Write-Output 'Setting up: install uv, build .venv, create the database, then ask you'
        Write-Output 'for an administrator sign-in and which AI provider to use.'
        Write-Output ''
        $Install = [switch]$true
    }
    Initialize-Environment -AllowInstall ($Install.IsPresent)
    # Run on every start, not only when the file is absent: config/local.toml
    # records an absolute secret_directory, so a project folder that was moved or
    # copied would otherwise keep pointing at the old machine's secrets - or fail
    # with an error that names the missing signing key and not the real cause.
    $runtimeConfig = $null
    $withoutDocker = $null
    if (-not $env:DIGITAL_BRAIN_CONFIG) {
        # The services production runs - PostgreSQL 16 as two roles, Redis over
        # TLS, a ClamAV daemon - from docker-compose.dev.yaml, so this machine is
        # configured the way a deployment is rather than the way a laptop is.
        # Without Docker it runs the way a laptop does instead, rather than not
        # at all: SQLite, waitress, and uploads not scanned.
        if ($NoDocker) {
            $withoutDocker = 'Starting without Docker (-NoDocker).'
        } elseif (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
            $withoutDocker = 'Docker is not installed, so starting without it.'
        } else {
            $previous = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            & docker info *> $null
            $dockerUp = ($LASTEXITCODE -eq 0)
            $ErrorActionPreference = $previous
            if (-not $dockerUp) {
                $withoutDocker = 'Docker is not running, so starting without it. Start Docker Desktop and restart for PostgreSQL, Redis and ClamAV.'
            }
        }
    }
    if ($withoutDocker) {
        Write-Warning $withoutDocker
        Invoke-Checked $PythonExecutable (@('scripts/init_local.py', '--no-services') + $modeArguments)
        # Only when local.toml names the Docker services: a machine that never
        # ran Docker has no such file and runs local.toml itself.
        $candidate = Join-Path $ProjectRoot 'config/local.nodocker.toml'
        if (Test-Path -LiteralPath $candidate) {
            $localConfig = $candidate
            # Every command below, and the server, reads it. Removed in finally.
            $env:DIGITAL_BRAIN_CONFIG = $localConfig
        }
    } elseif (-not $env:DIGITAL_BRAIN_CONFIG) {
        Invoke-Checked $PythonExecutable (@('scripts/init_local.py', '--services') + $modeArguments)
        $compose = @('compose', '-f', 'docker-compose.dev.yaml', '-p', 'digitalbrain-dev')
        Invoke-Docker ($compose + @('up', '-d', '--wait', 'postgres', 'redis'))
        # Not waited for: a first start downloads signatures for several minutes,
        # and until it answers an upload stays unscanned and is refused, as in
        # production.
        Invoke-Docker ($compose + @('up', '-d', 'clamd'))
        $runtimeConfig = Join-Path $ProjectRoot 'config/local.runtime.toml'
    }
    # Local convenience scripts must not perform production migrations implicitly.
    # Kept in a file: cmd.exe strips the quotes out of an inline -c one-liner.
    Invoke-Checked $PythonExecutable @('scripts/assert_development.py')
    Invoke-Checked $PythonExecutable @('manage.py', 'check', '--fail-level', 'WARNING')
    # As the owner, under the lock, as a deployment's migrate step: it also makes
    # or corrects the runtime role the server then connects as.
    Invoke-Checked $PythonExecutable @('manage.py', 'apply_migrations')
    if ($runtimeConfig) {
        # Once: this machine's SQLite data, copied into PostgreSQL. The file stays.
        Invoke-Checked $PythonExecutable @('scripts/move_to_postgres.py')
    }
    # After migrate: the user table has to exist before an administrator can.
    # A -Demo build creates its own administrator (siteadmin@db.com), so it is
    # not asked for here as well.
    if ($Install -and -not $Demo) { Install-Administrator }
    if ($Install -or $ConfigureAI) {
        # Unlike the administrator, an AI provider is optional - the platform runs
        # without one. A person who declines or mistypes should land on a working
        # site with a warning, not on a failed start.
        & $PythonExecutable 'scripts/ai_setup.py'
        if ($LASTEXITCODE -ne 0) {
            Write-Warning 'AI provider setup did not complete. Re-run with -ConfigureAI to try again.'
        }
    }
    if ($Demo) {
        # Before the server, not after: the script drives conversion and the
        # graph itself, so the site comes up with the demo already published and
        # no worker is competing for the same documents. Like the AI question, a
        # demo that cannot finish (a skipped credential, an unreachable Jira)
        # warns and still starts the site.
        & $PythonExecutable 'scripts/rebuild_demo.py'
        if ($LASTEXITCODE -ne 0) {
            Write-Warning 'The demo did not finish. Re-run with -Demo; it picks up where it stopped.'
        }
    }
    Invoke-Checked $PythonExecutable @('manage.py', 'collectstatic', '--noinput')
    $instance = [guid]::NewGuid().ToString()
    $arguments = @(('"' + $ServerScript + '"'), '--port', "$Port", '--instance', $instance)
    $basePython = (& $PythonExecutable -c 'import sys; print(sys._base_executable)').Trim()
    # The server connects as the runtime role, which can only touch rows; every
    # command above connected as the owner. Start-Process inherits this.
    if ($runtimeConfig) { $env:DIGITAL_BRAIN_CONFIG = $runtimeConfig }
    $started = Start-Process -FilePath $PythonExecutable -ArgumentList $arguments -WorkingDirectory $ProjectRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $RuntimeDirectory 'server.log') -RedirectStandardError (Join-Path $RuntimeDirectory 'server-error.log') -PassThru
    if ($runtimeConfig) { Remove-Item Env:DIGITAL_BRAIN_CONFIG }
    $state = [ordered]@{ ProjectRoot=$ProjectRoot; ProcessId=$started.Id; StartTicks=$started.StartTime.ToUniversalTime().Ticks.ToString(); Instance=$instance; Port=$Port; BasePython=$basePython }
    $state | ConvertTo-Json | Set-Content -LiteralPath $StateFile -Encoding utf8
    # Long enough for a laptop on battery, which Windows runs several times slower.
    if (-not (Wait-Ready -Port $Port -Seconds 90 -Process $started)) {
        $started.Refresh()
        $what = if ($started.HasExited) { 'stopped while it was starting' } else { 'did not answer within 90 seconds, and was stopped' }
        Stop-OwnedProcess ([pscustomobject]$state)
        Remove-Item -LiteralPath $StateFile
        throw "Digital Brain $what. No browser was opened and your data was not changed. The reason is at the end of  $(Join-Path $RuntimeDirectory 'server-error.log')  Then run  start-all.cmd  again."
    }
    Write-Output "Digital Brain is ready: http://127.0.0.1:$Port"
    # The .cmd, not the .ps1: Windows blocks .ps1 files out of the box.
    Write-Output 'Stop with stop-all.cmd. Logs: .runtime\server-error.log'
    exit (Show-Ready $Port)
} finally {
    if ($localConfig) { Remove-Item Env:DIGITAL_BRAIN_CONFIG -ErrorAction SilentlyContinue }
    Pop-Location
    $operationLock.Dispose()
}
