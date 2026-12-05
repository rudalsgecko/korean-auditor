# Register the two scheduled tasks of humanizer-kdb for the logged-on user.
#
#   HumanizerKDB-Server   starts the web server at logon, no window, no time limit
#   HumanizerKDB-Daily    runs the daily job at 08:00; if the PC was off, as soon as it is on
#
# Usage:   pwsh tools/register-tasks.ps1            register (or replace)
#          pwsh tools/register-tasks.ps1 -Remove    remove both
#
# Both run pythonw.exe (no console window); the server and the job write to logs/server.log
# and logs/daily.log. Letting other PCs reach port 8765 needs an inbound firewall rule, which
# takes administrator rights and is not done here:
#
#   New-NetFirewallRule -DisplayName 'humanizer-kdb' -Direction Inbound -Protocol TCP -LocalPort 8765 `
#       -RemoteAddress <company address range> -Action Allow
param(
    [switch]$Remove,
    [string]$Python = ''
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$names = @('HumanizerKDB-Server', 'HumanizerKDB-Daily')

if ($Remove) {
    foreach ($n in $names) {
        if (Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue) {
            Unregister-ScheduledTask -TaskName $n -Confirm:$false
            Write-Output "removed $n"
        }
    }
    return
}

if (-not $Python) {
    $py = (Get-Command python -ErrorAction Stop).Source
    $Python = Join-Path (Split-Path -Parent $py) 'pythonw.exe'
    if (-not (Test-Path $Python)) { $Python = $py }
}
if (-not (Test-Path $Python)) { throw "python not found: $Python" }

$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name

$serverAction = New-ScheduledTaskAction -Execute $Python -Argument '-m kdbsrv serve --log' -WorkingDirectory $root
$serverTrigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$serverSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName $names[0] -Action $serverAction -Trigger $serverTrigger -Settings $serverSettings -Force `
    -Description 'humanizer-kdb: web server for the Korean guideline votes' | Out-Null
Write-Output "registered $($names[0]): at logon of $user"

$dailyAction = New-ScheduledTaskAction -Execute $Python -Argument '-m kdbsrv daily --log' -WorkingDirectory $root
$dailyTrigger = New-ScheduledTaskTrigger -Daily -At '08:00'
$dailySettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $names[1] -Action $dailyAction -Trigger $dailyTrigger -Settings $dailySettings -Force `
    -Description 'humanizer-kdb: daily job (inbox, pull requests, scores, problems, assignment, notice)' | Out-Null
Write-Output "registered $($names[1]): daily at 08:00, runs when the PC is next on if it was missed"
Write-Output "python: $Python"
Write-Output "folder: $root"
