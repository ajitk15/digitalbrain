@echo off
title Digital Brain
:start
REM Windows defaults to the Restricted execution policy, which blocks .ps1
REM files outright. -ExecutionPolicy Bypass applies to this one process only and
REM changes nothing machine-wide - it is what makes this wrapper double-clickable.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-all.ps1" %*
REM Captured before anything else runs: pause itself succeeds and would erase it.
set "EXITCODE=%ERRORLEVEL%"
REM 4: it stopped, said why, and the person at this window asked to try again.
if "%EXITCODE%"=="4" goto start
REM 5: it stopped, and they chose to close.
if "%EXITCODE%"=="5" exit /b 1
REM 3: it is running, and the window says something that has to be read first.
if "%EXITCODE%"=="3" (
    pause
    exit /b 0
)
if not "%EXITCODE%"=="0" (
    echo.
    echo Digital Brain did not start. The message above explains why.
    REM Double-clicked from Explorer, this window closes the instant the script
    REM ends - which is exactly the first-run case where the error matters most.
    pause
)
exit /b %EXITCODE%
