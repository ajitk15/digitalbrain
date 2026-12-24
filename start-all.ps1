param(
    [ValidateRange(1024,65535)][int]$Port = 8000,
    # First-run setup for a machine that has never run this project: install uv
    # (or fall back to pip) and build the virtual environment. A start on a machine
    # with no environment does this by itself. An ordinary start keeps an existing
    # environment up to date but never downloads a toolchain, so what a normal run
    # does stays predictable. Any start in a window offers to create the owner's
    # account while there is none.
    [switch]$Install,
    # Ask which AI provider to use. Searching your own sources needs none, so no
    # other start asks; an owner can also choose one on the AI settings screen.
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
#: Whether somebody can sign in, once Install-Administrator has looked or asked.
$OwnerThere = $false

function Read-OwnerName {
    # What .env already names: a setup that stopped part way goes on from there.
    $envFile = Join-Path $ProjectRoot '.env'
    if (Test-Path -LiteralPath $envFile) {
        foreach ($line in Get-Content -LiteralPath $envFile) {
            $entry = $line.Trim()
            if (-not $entry -or $entry.StartsWith('#')) { continue }
            $parts = $entry -split '=', 2
            if ($parts[0].Trim() -eq 'SITE_ADMIN_USER_ID') { return $parts[1].Trim().Trim('"', "'") }
        }
    }
    return ''
}

function Save-OwnerName([string]$Identity) {
    # .env may legally hold this one key and nothing else, so writing the whole file
    # is not data loss - but only do it when the name is another one.
    if ((Read-OwnerName) -eq $Identity) { return }
    Set-Content -LiteralPath (Join-Path $ProjectRoot '.env') -Encoding utf8 -Value @(
        '# Optional bootstrap identity only. Set this to your chosen sign-in user ID.',
        '# No passwords, API keys, connection strings, or other settings belong here.',
        "SITE_ADMIN_USER_ID=$Identity"
    )
}

function Install-Administrator {
    <#
    .SYNOPSIS
    Make the owner's account by asking for it, where there is none and somebody to ask.
    Sets $OwnerThere. Leaves an account that exists alone: bootstrap_admin refuses to
    elevate or reset one, and nothing here goes round it.
    #>
    $state = Get-AdminState
    # Not known is not the same as missing: the site says so itself when it is asked.
    $script:OwnerThere = ($state -ne 'missing')
    if ($OwnerThere) {
        if ($state -eq 'present') { Write-Host '    There is one already. It was not changed.' }
        return
    }
    if (-not (Test-Person)) {
        Write-Host '    Skipped: there is nobody at this window to choose a password.'
        return
    }
    $name = Read-OwnerName
    if (-not $name) { $name = $DefaultAdministrator }
    while (-not $OwnerThere) {
        # Offered, not imposed: pressing Enter is the common case and should not
        # require inventing an identifier before the project has ever started.
        Write-Host ''
        $typed = (Read-Host "Name to sign in with. Press Enter for $name, or type LATER").Trim()
        if ($typed -match '^(later|l|no|n|q|quit)$') { return }
        if ($typed) { $name = $typed }
        Save-OwnerName $name
        # bootstrap_admin prompts for the password itself and reads it hidden, so it
        # never reaches a file, an argument or this console's history. The name is
        # read from .env unless this window's environment has one of its own.
        $previous = $env:SITE_ADMIN_USER_ID
        $env:SITE_ADMIN_USER_ID = $name
        # Out-Host, because Show-Ready calls this too and returns a number: what a
        # program prints inside a function that returns something is returned with it.
        try { & $PythonExecutable 'manage.py' 'bootstrap_admin' | Out-Host } finally {
            if ($null -eq $previous) { Remove-Item Env:SITE_ADMIN_USER_ID } else { $env:SITE_ADMIN_USER_ID = $previous }
        }
        if ($LASTEXITCODE -eq 0) { $script:OwnerThere = $true; return }
        Write-Host '    No account was made. Try again here, or leave it for later.'
    }
}

function Show-Ready([int]$ReadyPort, [switch]$Asked) {
    # The last thing a start does, and only once the site answers. Returns what the
    # window should do: 0 close, 3 stay, because something on it has to be read.
    $address = "http://127.0.0.1:$ReadyPort"
    if (-not $Asked) {
        # It was running already, so no step of this start has looked yet.
        if ((Get-AdminState) -eq 'missing') {
            Write-Host ''
            Write-Host 'Finish setup: create the account you sign in with.'
            Install-Administrator
        } else { $script:OwnerThere = $true }
    }
    if (-not $OwnerThere) {
        Write-Host ''
        Write-Host 'Nobody can sign in yet: this copy has no owner account.'
        Write-Host 'To finish, double-click  start-all.cmd  or run it in a window of your own.'
        Write-Host 'It asks for a name and a password. Nothing has to be stopped first.'
        Write-Host ''
        return 3
    }
    if ($NoBrowser -or -not (Test-BrowserWanted)) { return 0 }
    if (Open-Browser $address) { return 0 }
    return 3
}

# Read in finally, which also runs when this stops before choosing one: unset, it
# failed there under strict mode and hid the message that mattered.
$localConfig = $null
$operationLock = $null
$modeArguments = @()
$begun = [DateTime]::UtcNow
Push-Location $ProjectRoot
try {
    # Before anything is stopped or written: these two cannot do what they say.
    if ($Mode) {
        if ($env:DIGITAL_BRAIN_CONFIG) {
            throw "-Mode changes config/local.toml, but DIGITAL_BRAIN_CONFIG names $env:DIGITAL_BRAIN_CONFIG."
        }
        if ($Demo -and $Mode -eq 'enterprise') {
            throw '-Demo builds the demonstration, which needs demo settings. Use -Demo -Mode demo, or -Mode enterprise alone.'
        }
        $modeArguments = @('--mode', $Mode)
    }
    $operationLock = Lock-Lifecycle
    if (Test-Path -LiteralPath $StartLog) { Remove-Item -LiteralPath $StartLog }
    if (Test-Path -LiteralPath $StateFile) {
        $state = Get-Content -LiteralPath $StateFile -Raw | ConvertFrom-Json
        $existing = Get-OwnedProcess $state
        if ($null -ne $existing) {
            if (-not ($Mode -or $Demo -or $ConfigureAI)) {
                Write-Output "Digital Brain is already running at http://127.0.0.1:$($state.Port)"
                if (-not (Wait-Ready -Port ([int]$state.Port) -Seconds 15 -Process $existing)) {
                    throw 'It is running but does not answer, so no browser was opened. Run  stop-all.cmd  then  start-all.cmd  to restart it. Your data is kept.'
                }
                # The settings the server was started with, so that "is there an owner
                # account" is asked of the database it reads.
                $used = $state.PSObject.Properties['Config']
                if ($used -and $used.Value -and -not $env:DIGITAL_BRAIN_CONFIG) {
                    $localConfig = [string]$used.Value
                    $env:DIGITAL_BRAIN_CONFIG = $localConfig
                }
                exit (Show-Ready ([int]$state.Port))
            }
            # A running server reads its settings once, as it starts, and choosing an AI
            # provider can change one. The demonstration is built with nothing else
            # converting the same documents. So each of the three starts it again.
            $why = if ($Mode) { "with $Mode settings" } elseif ($Demo) { 'to build the demonstration' } else { 'to choose an AI provider' }
            Write-Output "Restarting Digital Brain $why."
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
    $firstRun = -not (Test-Path -LiteralPath $PythonExecutable)
    if ($firstRun) {
        $Install = [switch]$true
        Write-Host 'Digital Brain is not set up on this computer yet. This does it, in four steps.'
        Write-Host 'You will be asked once, for the name and password you want to sign in with.'
        Write-Host 'The first sign-in offers to add an authenticator app on your phone. It can wait.'
    }
    $about = if ($firstRun) { @(
        'Downloads Python and the parts Digital Brain is built from, into this folder.',
        'This is the long step, and the only one that needs the internet. Later starts,',
        'and searching your own notes and files, work without it.') } else { @('Checks the parts are complete and the database is up to date.') }
    Start-Stage 'Prepare the parts' $about -Hint $(if ($firstRun) { 'If this computer is offline, connect it first.' } else { 'All of what was said is in  .runtime\start.log' })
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
    # What this machine's settings became is said when they were made or changed. What is
    # true of every start - that no account was made, and where the key is - is in the log.
    $said = if ($firstRun -and -not $Mode) { '(?i)warning' } else { '^(?!Local configuration (created|ready)|No \.env was created)' }
    if ($withoutDocker) {
        # Not a warning on a laptop that never had it: nothing is missing for one person.
        if ($firstRun) { Write-Host '    Docker is optional and not in use here, so one file holds your notes.' }
        else { Write-Host "    $withoutDocker" }
        Invoke-Quiet $PythonExecutable (@('scripts/init_local.py', '--no-services') + $modeArguments) -Show $said
        # Only when local.toml names the Docker services: a machine that never
        # ran Docker has no such file and runs local.toml itself.
        $candidate = Join-Path $ProjectRoot 'config/local.nodocker.toml'
        if (Test-Path -LiteralPath $candidate) {
            $localConfig = $candidate
            # Every command below, and the server, reads it. Removed in finally.
            $env:DIGITAL_BRAIN_CONFIG = $localConfig
        }
    } elseif (-not $env:DIGITAL_BRAIN_CONFIG) {
        Invoke-Quiet $PythonExecutable (@('scripts/init_local.py', '--services') + $modeArguments) -Show $said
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
    Invoke-Quiet $PythonExecutable @('scripts/assert_development.py')
    Invoke-Quiet $PythonExecutable @('manage.py', 'check', '--fail-level', 'WARNING')
    # As the owner, under the lock, as a deployment's migrate step: it also makes
    # or corrects the runtime role the server then connects as.
    Invoke-Quiet $PythonExecutable @('manage.py', 'apply_migrations')
    if ($runtimeConfig) {
        # Once: this machine's SQLite data, copied into PostgreSQL. The file stays.
        Invoke-Checked $PythonExecutable @('scripts/move_to_postgres.py')
    }
    Invoke-Quiet $PythonExecutable @('manage.py', 'collectstatic', '--noinput')
    # After migrate: the user table has to exist before an administrator can.
    Start-Stage 'Create the owner account' @('The account you sign in with here. It can open and change everything.')
    if ($Demo) {
        # A -Demo build creates its own administrator (siteadmin@db.com), so it is
        # not asked for here as well.
        Write-Host '    The demonstration makes its own.'
    } else { Install-Administrator }
    if ($ConfigureAI) {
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
        # It makes its administrator, unless it stopped before that. Looked at, never
        # assumed: a site nobody can sign in to is not opened.
        Install-Administrator
    }
    $about = @('Usually under a minute. It answers on this computer only.')
    if (($Install -or -not $OwnerThere) -and -not $ConfigureAI) { $about += 'Searching your own notes and files needs no AI and no key. An owner can choose AI', 'answers later: More, AI settings. Or run  start-all.cmd -ConfigureAI' }
    Start-Stage 'Start the service' $about
    $instance = [guid]::NewGuid().ToString()
    $arguments = @(('"' + $ServerScript + '"'), '--port', "$Port", '--instance', $instance)
    $basePython = (& $PythonExecutable -c 'import sys; print(sys._base_executable)').Trim()
    $usedConfig = $env:DIGITAL_BRAIN_CONFIG
    # The server connects as the runtime role, which can only touch rows; every
    # command above connected as the owner. Start-Process inherits this.
    if ($runtimeConfig) { $env:DIGITAL_BRAIN_CONFIG = $runtimeConfig }
    $started = Start-Process -FilePath $PythonExecutable -ArgumentList $arguments -WorkingDirectory $ProjectRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $RuntimeDirectory 'server.log') -RedirectStandardError (Join-Path $RuntimeDirectory 'server-error.log') -PassThru
    if ($runtimeConfig) { Remove-Item Env:DIGITAL_BRAIN_CONFIG }
    $state = [ordered]@{ ProjectRoot=$ProjectRoot; ProcessId=$started.Id; StartTicks=$started.StartTime.ToUniversalTime().Ticks.ToString(); Instance=$instance; Port=$Port; BasePython=$basePython; Config=$usedConfig }
    $state | ConvertTo-Json | Set-Content -LiteralPath $StateFile -Encoding utf8
    # Long enough for a laptop on battery, which Windows runs several times slower.
    if (-not (Wait-Ready -Port $Port -Seconds 90 -Process $started)) {
        $started.Refresh()
        $what = if ($started.HasExited) { 'stopped while it was starting' } else { 'did not answer within 90 seconds, and was stopped' }
        Stop-OwnedProcess ([pscustomobject]$state)
        Remove-Item -LiteralPath $StateFile
        throw "Digital Brain $what. No browser was opened and your data was not changed. The reason is at the end of  $(Join-Path $RuntimeDirectory 'server-error.log')  Then run  start-all.cmd  again."
    }
    $opens = $OwnerThere -and -not $NoBrowser -and (Test-BrowserWanted)
    Start-Stage $(if ($opens) { 'Open your browser' } else { 'Ready to open' })
    Write-Host "    Digital Brain is ready: http://127.0.0.1:$Port"
    $took = [int][Math]::Ceiling(([DateTime]::UtcNow - $begun).TotalSeconds)
    # The .cmd, not the .ps1: Windows blocks .ps1 files out of the box.
    Write-Host "    This start took $took s. Stop it with  stop-all.cmd   Logs: .runtime\server-error.log"
    $Stage.Began = $null
    exit (Show-Ready $Port -Asked)
} catch {
    $reason = $_.Exception.Message
    # Before anything is asked: the window can wait at the question for as long as it is
    # left open, and what it says to do may be stop-all.cmd, which needs this lock.
    if ($operationLock) { $operationLock.Dispose(); $operationLock = $null }
    exit (Show-Failure $reason)
} finally {
    if ($localConfig) { Remove-Item Env:DIGITAL_BRAIN_CONFIG -ErrorAction SilentlyContinue }
    Pop-Location
    if ($operationLock) { $operationLock.Dispose() }
}
