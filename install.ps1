<#
.SYNOPSIS
  Installs (or updates) the ArabicRTL package into Sublime Text 4. Works offline.
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File install.ps1
.PARAMETER DataDir
  Sublime's data folder, for a portable copy (its "Data" folder).
.PARAMETER Uninstall
  Removes the package again.
#>
param([string]$DataDir, [switch]$Uninstall)
$ErrorActionPreference = 'Stop'

if (-not $DataDir) {
    # Sublime Text 4 keeps using the version 3 folder when only that one exists.
    $new = Join-Path $env:APPDATA 'Sublime Text'
    $old = Join-Path $env:APPDATA 'Sublime Text 3'
    $DataDir = if (-not (Test-Path -LiteralPath $new) -and (Test-Path -LiteralPath $old)) { $old } else { $new }
}
$packages = Join-Path $DataDir 'Packages'
$target = Join-Path $packages 'ArabicRTL'
$source = Join-Path $PSScriptRoot 'ArabicRTL'

if ($Uninstall) {
    if (Test-Path -LiteralPath $target) { Remove-Item -LiteralPath $target -Recurse -Force }
    Write-Host "Removed $target"
    return
}
if (-not (Test-Path -LiteralPath (Join-Path $source 'rtl_inplace.py'))) { throw "Package files not found in $source" }

New-Item -ItemType Directory -Force $packages | Out-Null
# Copied beside Packages first and moved in complete: a running Sublime loads
# the package the moment it appears.
$staging = Join-Path $DataDir ('ArabicRTL.' + [guid]::NewGuid().ToString('N'))
Copy-Item -LiteralPath $source -Destination $staging -Recurse
Get-ChildItem -LiteralPath $staging -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force
if (Test-Path -LiteralPath $target) { Remove-Item -LiteralPath $target -Recurse -Force }
Move-Item -LiteralPath $staging -Destination $target
Write-Host "Installed to $target"
Write-Host 'Restart Sublime Text if it is open.'
