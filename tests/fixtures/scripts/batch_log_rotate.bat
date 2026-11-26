@echo off
REM Rotate log files in a directory, keeping only the newest N files.
setlocal enabledelayedexpansion

set "LOG_DIR=%~1"
set "KEEP=%~2"
if "%LOG_DIR%"=="" set "LOG_DIR=."
if "%KEEP%"=="" set "KEEP=10"

set /a count=0
for /f "delims=" %%F in ('dir /b /a-d /o-d "%LOG_DIR%\*.log" 2^>nul') do (
    set /a count+=1
    if !count! GTR %KEEP% (
        echo Deleting old log: %%F
        del "%LOG_DIR%\%%F"
    )
)
endlocal
