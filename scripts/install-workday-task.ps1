# Check the Workday companies from this PC (GitHub's shared servers are refused by Workday).
#
#   powershell -ExecutionPolicy Bypass -File scripts\install-workday-task.ps1
#
# Creates a scheduled task "jobwatcher-workday" for your user (no admin rights needed) that runs
# `jobwatcher check --only workday` every hour while you are logged in, hidden, with its own database
# (jobwatcher-workday.db) and log (jobwatcher-workday.log). Each Workday company is still checked only
# every 4 hours (check_every_minutes in config.toml), spread over the hours, so Workday sees a light,
# steady load. Alerts go to the same ntfy topic: the env var JOBWATCHER_NTFY_TOPIC must be set for
# your user. The first run records the jobs already open without alerting.
# Remove it with:  Unregister-ScheduledTask -TaskName jobwatcher-workday -Confirm:$false

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
$config = Join-Path $root "config.toml"
$db = Join-Path $root "jobwatcher-workday.db"
$logFile = Join-Path $root "jobwatcher-workday.log"

if (-not [Environment]::GetEnvironmentVariable("JOBWATCHER_NTFY_TOPIC", "User")) {
    throw "Set your ntfy topic for your user first: [Environment]::SetEnvironmentVariable('JOBWATCHER_NTFY_TOPIC', '<topic>', 'User')"
}
if (-not (Test-Path $pythonw)) {
    Write-Host "Setting up the Python environment first (uv sync)..."
    Push-Location $root
    uv sync
    Pop-Location
}

$user = "$env:USERDOMAIN\$env:USERNAME"
$action = New-ScheduledTaskAction -Execute $pythonw `
    -Argument "-m jobwatcher --config `"$config`" --log-file `"$logFile`" check --only workday --db `"$db`"" `
    -WorkingDirectory $root

$hourly = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Hours 1)
$atLogon = New-ScheduledTaskTrigger -AtLogOn -User $user

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 50)

$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName "jobwatcher-workday" -Action $action -Trigger @($hourly, $atLogon) `
    -Settings $settings -Principal $principal -Force `
    -Description "Checks the Workday companies in config.toml for new student jobs (GitHub checks the rest)." | Out-Null

Write-Host "Workday checks run every hour from this PC (first run in about a minute)."
Write-Host "Log file: $logFile"
