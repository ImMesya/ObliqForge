#Requires -Version 7.2
param([string]$RuntimeDirectory)
$ErrorActionPreference = 'Stop'
$desktop = Join-Path (Split-Path $PSScriptRoot) 'out/build-studio/obliqforge.exe'
if (!(Test-Path -LiteralPath $desktop -PathType Leaf)) {
    throw "Missing Studio build at $desktop. Run scripts/build-3D.ps1 -Preset win-studio."
}
$window = [Diagnostics.ProcessStartInfo]::new($desktop)
$window.UseShellExecute = $false
$window.WorkingDirectory = Split-Path $desktop
if ($RuntimeDirectory) {
    $window.ArgumentList.Add('--start-worker')
    $window.ArgumentList.Add('--runtime')
    $window.ArgumentList.Add((Resolve-Path -LiteralPath $RuntimeDirectory).Path)
}
[Diagnostics.Process]::Start($window).Dispose()
