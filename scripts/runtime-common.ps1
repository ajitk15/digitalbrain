Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path $PSScriptRoot -Parent
$RuntimeDirectory = Join-Path $ProjectRoot '.runtime'
$StateFile = Join-Path $RuntimeDirectory 'services.json'
$LifecycleLock = Join-Path $RuntimeDirectory 'lifecycle.lock'
$PythonExecutable = Join-Path $ProjectRoot '.venv/Scripts/python.exe'
$ServerScript = Join-Path $ProjectRoot 'scripts/serve.py'
# What each command of a start printed. Only what somebody has to read is on screen.
$StartLog = Join-Path $RuntimeDirectory 'start.log'

function Invoke-Checked {
    param([string]$Executable, [string[]]$Arguments)
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Command failed (exit $LASTEXITCODE): $Executable" }
}

function Invoke-Quiet {
    <#
    .SYNOPSIS
    Run a command, keep what it says in start.log, and show only the lines that matter.
    All of it is shown when the command fails, because then it is the reason.
    #>
    param([string]$Executable, [string[]]$Arguments, [string]$Show = '(?i)warning|waiting')
    $previous = $ErrorActionPreference
    # Windows PowerShell ends the script on a native command's first line of stderr
    # when its output is read. Only the exit code decides.
    $ErrorActionPreference = 'Continue'
    try {
        $said = @(& $Executable @Arguments 2>&1 | ForEach-Object { "$_" })
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
    [IO.Directory]::CreateDirectory($RuntimeDirectory) | Out-Null
    Add-Content -LiteralPath $StartLog -Encoding utf8 -Value (@("> $($Arguments -join ' ')") + $said)
    $shown = if ($code -ne 0) { $said } else { $said | Where-Object { $_ -match $Show } }
    foreach ($line in $shown) { Write-Host "    $line" }
    if ($code -ne 0) { throw "Command failed (exit $code): $Executable $($Arguments[0])" }
}

# The stages a start goes through, by name. Each says what it is doing and, where it can
# take long, why; then how long it really took. Nothing here estimates a share done.
$Stage = @{ Number = 0; Of = 4; Name = ''; Began = $null; Hint = '' }

function Start-Stage {
    param([string]$Name, [string[]]$About = @(), [string]$Hint = '')
    Complete-Stage
    $Stage.Number += 1
    $Stage.Name = $Name
    $Stage.Hint = $Hint
    $Stage.Began = [DateTime]::UtcNow
    Write-Host ''
    Write-Host "Step $($Stage.Number) of $($Stage.Of)  $Name"
    foreach ($line in $About) { Write-Host "    $line" }
}

function Complete-Stage {
    if ($null -eq $Stage.Began) { return }
    $seconds = [int][Math]::Ceiling(([DateTime]::UtcNow - $Stage.Began).TotalSeconds)
    Write-Host "    Done in $seconds s."
    $Stage.Began = $null
}

function Test-Person {
    <#
    .SYNOPSIS
    Whether somebody is at this window to read it and type an answer.
    A script, a scheduled task or a pipe is never asked anything.
    #>
    return [Environment]::UserInteractive -and -not [Console]::IsOutputRedirected -and
        -not [Console]::IsInputRedirected
}

function Show-Failure {
    <#
    .SYNOPSIS
    Say which step stopped, why, and what to do; then ask, where there is somebody to ask.
    Returns the exit code start-all.cmd acts on: 4 try again, 5 they chose to close, 1 nobody to ask.
    #>
    param([string]$Reason)
    $Stage.Began = $null
    Write-Host ''
    if ($Stage.Number) {
        Write-Host "Digital Brain did not start. It stopped at step $($Stage.Number) of $($Stage.Of), $($Stage.Name)."
    } else {
        Write-Host 'Digital Brain did not start.'
    }
    Write-Host ''
    foreach ($line in ($Reason -split "`r?`n")) { Write-Host "    $line" }
    if ($Stage.Hint) { Write-Host "    $($Stage.Hint)" }
    Write-Host ''
    Write-Host 'Your notes, files and account are as they were.'
    if (-not (Test-Person)) { return 1 }
    $answer = Read-Host 'Press Enter to try again, or type Q and press Enter to close'
    if ($answer.Trim() -match '^(q|quit|close|exit|n|no)$') { return 5 }
    return 4
}

function Lock-Lifecycle {
    [IO.Directory]::CreateDirectory($RuntimeDirectory) | Out-Null
    try {
        return [IO.File]::Open($LifecycleLock, 'OpenOrCreate', 'ReadWrite', 'None')
    } catch {
        throw 'Another start/stop operation is in progress. Try again after it finishes.'
    }
}

function Wait-Ready {
    <#
    .SYNOPSIS
    Whether this port answers as a ready Digital Brain within the time given.
    Stops early when the process that should answer has ended.
    #>
    param([int]$Port, [int]$Seconds, $Process = $null)
    $until = [DateTime]::UtcNow.AddSeconds($Seconds)
    do {
        if ($Process) { $Process.Refresh(); if ($Process.HasExited) { return $false } }
        try {
            $health = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health/ready" -TimeoutSec 2
            if ($health.status -eq 'ready') { return $true }
        } catch { }
        Start-Sleep -Milliseconds 500
    } while ([DateTime]::UtcNow -lt $until)
    return $false
}

function Test-BrowserWanted {
    <#
    .SYNOPSIS
    Whether somebody is at this window to see a browser open.
    A script or a scheduled task redirects what this prints, and gets none.
    DIGITAL_BRAIN_OPEN_WITH names a program to open the address with instead of the
    default browser, and is asking for one.
    #>
    if ($env:DIGITAL_BRAIN_OPEN_WITH) { return $true }
    return Test-Person
}

function Open-Browser {
    <#
    .SYNOPSIS
    Open one tab on the address. False, with the address left on screen, if it could not.
    Called only after Wait-Ready.
    #>
    param([string]$Url)
    try {
        if ($env:DIGITAL_BRAIN_OPEN_WITH) {
            Start-Process -FilePath $env:DIGITAL_BRAIN_OPEN_WITH -ArgumentList $Url -ErrorAction Stop | Out-Null
        } else {
            Start-Process -FilePath $Url -ErrorAction Stop | Out-Null
        }
        return $true
    } catch {
        Write-Host ''
        Write-Host 'Your browser could not be opened from here. Digital Brain is running.'
        Write-Host 'Copy this address into a browser:'
        Write-Host ''
        Write-Host "    $Url"
        Write-Host ''
        return $false
    }
}

function Get-PortProblem {
    <#
    .SYNOPSIS
    What to tell somebody whose port is taken: by what, and the command that avoids it.
    Nothing here stops the other program.
    #>
    param([int]$Port)
    $holder = ''
    try {
        $owner = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop | Select-Object -First 1
        $holder = " by $((Get-Process -Id $owner.OwningProcess -ErrorAction Stop).ProcessName)"
    } catch { }
    $next = if ($Port -lt 65535) { $Port + 1 } else { $Port - 1 }
    return "Port $Port is already in use$holder, which was left running. Nothing was started. Use another port:  start-all.cmd -Port $next"
}

function Get-OwnedProcess {
    param($State)
    # A copied or moved project folder brings .runtime/services.json with it. That
    # file describes a process on the old machine, or under the old path - stale,
    # not suspicious. Discard it so the caller can start cleanly. The checks below
    # stay fatal: those guard against acting on a live process we do not own.
    if ([string]$State.ProjectRoot -ne $ProjectRoot) { return $null }
    $process = Get-Process -Id ([int]$State.ProcessId) -ErrorAction SilentlyContinue
    if ($null -eq $process) { return $null }
    # Creation timestamp defeats PID reuse. Absolute executable and command line prove ownership.
    if ($process.StartTime.ToUniversalTime().Ticks.ToString() -ne [string]$State.StartTicks) {
        throw 'Saved PID has been reused; refusing to stop or adopt an unrelated process.'
    }
    if ($process.Path -ne $PythonExecutable) { throw 'Executable mismatch; refusing process action.' }
    $details = Get-CimInstance Win32_Process -Filter "ProcessId=$($process.Id)"
    if (-not $details.CommandLine.Contains($ServerScript) -or
        -not $details.CommandLine.Contains([string]$State.Instance)) {
        throw 'Command-line ownership could not be verified; refusing process action.'
    }
    return $process
}

function Stop-ConverterChildren {
    param([int]$ServiceProcessId, $State)
    $extractScript = Join-Path $ProjectRoot 'scripts/extract_text.py'
    $originalsRoot = Join-Path $ProjectRoot '.runtime'
    $descendants = Get-CimInstance Win32_Process -Filter "ParentProcessId=$ServiceProcessId"
    foreach ($descendant in $descendants) {
        if ($descendant.ExecutablePath -eq (Join-Path ([Environment]::SystemDirectory) 'conhost.exe')) { continue }
        if (($descendant.ExecutablePath -eq $State.BasePython -or $descendant.ExecutablePath -eq $PythonExecutable) -and
            $descendant.CommandLine.Contains($extractScript) -and
            $descendant.CommandLine.Contains($originalsRoot)) {
            Stop-ConverterChildren -ServiceProcessId $descendant.ProcessId -State $State
            $result = Invoke-CimMethod -InputObject $descendant -MethodName Terminate
            if ($result.ReturnValue -ne 0 -and (Get-Process -Id $descendant.ProcessId -ErrorAction SilentlyContinue)) {
                throw 'Could not stop the verified document converter.'
            }
        } elseif ($descendant.ExecutablePath -eq (Join-Path $ProjectRoot '.venv/Lib/site-packages/claude_agent_sdk/_bundled/claude.exe') -and
            (($descendant.CommandLine.Contains('--no-session-persistence') -and
              $descendant.CommandLine.Contains('--strict-mcp-config') -and
              $descendant.CommandLine.Contains('--tools')) -or
             $descendant.CommandLine.Contains('--version'))) {
            # Only the bundled, text-only SDK process descending from our verified worker.
            Stop-ConverterChildren -ServiceProcessId $descendant.ProcessId -State $State
            $result = Invoke-CimMethod -InputObject $descendant -MethodName Terminate
            if ($result.ReturnValue -ne 0 -and (Get-Process -Id $descendant.ProcessId -ErrorAction SilentlyContinue)) {
                throw 'Could not stop the verified Claude SDK process.'
            }
        } elseif (($descendant.ExecutablePath -eq $State.BasePython -or $descendant.ExecutablePath -eq $PythonExecutable) -and
            $descendant.CommandLine.Contains('from multiprocessing.spawn import spawn_main') -and
            $descendant.CommandLine.Contains("parent_pid=$ServiceProcessId,")) {
            # A web process (web_processes over 1): an interpreter our verified server
            # started, naming it as its parent. An answer it is writing may own a CLI.
            Stop-ConverterChildren -ServiceProcessId $descendant.ProcessId -State $State
            $result = Invoke-CimMethod -InputObject $descendant -MethodName Terminate
            if ($result.ReturnValue -ne 0 -and (Get-Process -Id $descendant.ProcessId -ErrorAction SilentlyContinue)) {
                throw 'Could not stop the verified web process.'
            }
        } else {
            throw 'Unexpected converter child; refusing to terminate it.' 
        }
    }
}

function Stop-OwnedProcess {
    param($State)
    $owned = Get-OwnedProcess $State
    if ($null -eq $owned) { return }
    # Windows venv launchers may own a base-Python child; verify both before terminating.
    $children = Get-CimInstance Win32_Process -Filter "ParentProcessId=$($owned.Id)"
    foreach ($child in $children) {
        if ($child.ExecutablePath -eq (Join-Path ([Environment]::SystemDirectory) 'conhost.exe')) { continue }
        if ($child.CommandLine.Contains($ServerScript) -and
            $child.CommandLine.Contains([string]$State.Instance) -and
            ($child.ExecutablePath -eq $State.BasePython -or $child.ExecutablePath -eq $PythonExecutable)) {
            Stop-ConverterChildren -ServiceProcessId $child.ProcessId -State $State
            $result = Invoke-CimMethod -InputObject $child -MethodName Terminate
            if ($result.ReturnValue -ne 0) { throw 'Could not stop the verified Python worker.' }
        } else {
            throw 'Unexpected child process; refusing to terminate it.'
        }
    }
    $parentDetails = Get-CimInstance Win32_Process -Filter "ProcessId=$($owned.Id)"
    if ($null -ne $parentDetails) {
        $result = Invoke-CimMethod -InputObject $parentDetails -MethodName Terminate
        if ($result.ReturnValue -ne 0) { throw 'Could not stop the verified server launcher.' }
    }
}
