<#
.SYNOPSIS
Find the largest files inside a directory tree above a minimum size in MB.
#>
param(
    [string]$Root = ".",
    [int]$MinSizeMB = 50,
    [int]$Top = 20
)

$threshold = $MinSizeMB * 1MB
Get-ChildItem -Path $Root -Recurse -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Length -ge $threshold } |
    Sort-Object Length -Descending |
    Select-Object -First $Top @{Name="SizeMB";Expression={[math]::Round($_.Length / 1MB, 2)}}, FullName |
    Format-Table -AutoSize
