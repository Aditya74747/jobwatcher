# Run jobwatcher in the background whenever you are logged in to Windows.
#
#   powershell -ExecutionPolicy Bypass -File scripts\install-autostart.ps1
#
# Creates a scheduled task named "jobwatcher" for your user (no admin rights needed) that:
#   - starts hidden (no window) when you log in, and right now;
#   - is restarted if it ever stops (checked every hour, and 5 minutes after a crash);
#   - never runs twice at the same time.
# Remove it again with scripts\uninstall-autostart.ps1

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
$config = Join-Path $root "config.toml"
$logFile = Join-Path $root "jobwatcher.log"

if (-not (Test-Path $pythonw)) {
    Write-Host "Setting up the Python environment first (uv sync)..."
    Push-Location $root
    uv sync
    Pop-Location
}
if (-not (Test-Path $config)) { throw "No config.toml in $root. Run: uv run jobwatcher init" }

$user = "$env:USERDOMAIN\$env:USERNAME"
$action = New-ScheduledTaskAction -Execute $pythonw `
    -Argument "-m jobwatcher --config `"$config`" --log-file `"$logFile`" watch" `
    -WorkingDirectory $root

$atLogon = New-ScheduledTaskTrigger -AtLogOn -User $user
# Hourly safety net: if the watcher has stopped for any reason, this starts it again.
$hourly = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Hours 1)

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 5) `
    -ExecutionTimeLimit ([TimeSpan]::Zero)

$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName "jobwatcher" -Action $action -Trigger @($atLogon, $hourly) `
    -Settings $settings -Principal $principal -Force `
    -Description "Checks company career pages for new student jobs and sends alerts." | Out-Null

Start-ScheduledTask -TaskName "jobwatcher"
Write-Host "jobwatcher is running in the background and will start again each time you log in."
Write-Host "Log file: $logFile"
