# Stop jobwatcher and remove it from the login tasks.
#   powershell -ExecutionPolicy Bypass -File scripts\uninstall-autostart.ps1

$task = Get-ScheduledTask -TaskName "jobwatcher" -ErrorAction SilentlyContinue
if ($task) {
    Stop-ScheduledTask -TaskName "jobwatcher" -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName "jobwatcher" -Confirm:$false
    Write-Host "Removed the jobwatcher task. It will no longer run in the background."
} else {
    Write-Host "There is no jobwatcher task installed."
}
