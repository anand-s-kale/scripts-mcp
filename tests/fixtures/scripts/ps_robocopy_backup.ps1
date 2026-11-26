<#
.SYNOPSIS
Mirror a source folder to a backup destination using Robocopy with retries and logging.
#>
param(
    [Parameter(Mandatory=$true)][string]$Source,
    [Parameter(Mandatory=$true)][string]$Destination,
    [string]$LogFile = ".\robocopy-backup.log"
)

$argsList = @(
    $Source, $Destination, "/MIR", "/R:3", "/W:5", "/NFL", "/NDL", "/NP", "/LOG:$LogFile"
)
& robocopy @argsList
$code = $LASTEXITCODE
if ($code -ge 8) {
    throw "Robocopy failed with exit code $code"
}
Write-Output "Backup completed (robocopy exit code $code)"
