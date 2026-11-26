<#
.SYNOPSIS
Generate a Windows disk usage report for all local fixed drives.
#>
param(
    [string]$OutCsv = ".\disk-report.csv"
)

$drives = Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" | ForEach-Object {
    $sizeGb = [math]::Round($_.Size / 1GB, 2)
    $freeGb = [math]::Round($_.FreeSpace / 1GB, 2)
    $usedPct = if ($_.Size -gt 0) { [math]::Round((($_.Size - $_.FreeSpace) / $_.Size) * 100, 1) } else { 0 }
    [PSCustomObject]@{
        Drive   = $_.DeviceID
        Label   = $_.VolumeName
        SizeGB  = $sizeGb
        FreeGB  = $freeGb
        UsedPct = $usedPct
    }
}

$drives | Format-Table -AutoSize
$drives | Export-Csv -Path $OutCsv -NoTypeInformation -Encoding UTF8
Write-Output "Saved disk report to $OutCsv"
