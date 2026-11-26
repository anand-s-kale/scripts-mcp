<#
.SYNOPSIS
List processes listening on local TCP ports with process name and PID.
#>
param(
    [int]$Port = 0
)

$conns = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue
if ($Port -gt 0) {
    $conns = $conns | Where-Object { $_.LocalPort -eq $Port }
}

$conns | Sort-Object LocalPort | ForEach-Object {
    $proc = Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue
    [PSCustomObject]@{
        Port        = $_.LocalPort
        Address     = $_.LocalAddress
        PID         = $_.OwningProcess
        ProcessName = $proc.ProcessName
    }
} | Format-Table -AutoSize
