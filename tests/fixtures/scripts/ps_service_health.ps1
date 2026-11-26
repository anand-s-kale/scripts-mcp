<#
.SYNOPSIS
Check health status of specified Windows services and restart stopped ones if requested.
#>
param(
    [string[]]$ServiceNames = @("Spooler", "W32Time"),
    [switch]$RestartStopped
)

foreach ($name in $ServiceNames) {
    $svc = Get-Service -Name $name -ErrorAction SilentlyContinue
    if ($null -eq $svc) {
        Write-Warning "Service '$name' not found."
        continue
    }
    Write-Output "$($svc.Name): $($svc.Status)"
    if ($RestartStopped -and $svc.Status -ne "Running") {
        Start-Service -Name $svc.Name
        Write-Output "Started $($svc.Name)"
    }
}
