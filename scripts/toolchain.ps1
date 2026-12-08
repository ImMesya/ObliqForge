Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$local = Join-Path $repo '.local'
function Use-Compiler {
    $finder = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio/Installer/vswhere.exe'
    $vs = & $finder -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if (-not $vs) { throw 'MSVC x64 tools with v143 14.44 required' }
    $setup = Join-Path $vs 'VC/Auxiliary/Build/vcvars64.bat'
    $vars = & cmd.exe /d /c ('call "{0}" -vcvars_ver=14.44 10.0.26100.0 >nul && set' -f $setup)
    if ($LASTEXITCODE) { throw 'Cannot activate v143' }
    foreach ($line in $vars) {
        if ($line -match '^([^=]+)=(.*)$') { [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2], 'Process') }
    }
    $bundle = Join-Path $vs 'Common7/IDE/CommonExtensions/Microsoft/CMake'
    $env:PATH = "$bundle/CMake/bin;$bundle/Ninja;$env:PATH"
    if (-not (Get-Command cl -ErrorAction SilentlyContinue)) { throw 'v143 compiler unavailable' }
}
function Get-VerifiedFile([string]$Url, [string]$Hash, [string]$Destination) {
    Write-Host "$Url SHA256 $Hash"
    if (-not (Test-Path -LiteralPath $Destination)) {
        New-Item -ItemType Directory -Path (Split-Path $Destination) -Force | Out-Null
        & curl.exe -fLsS --retry 3 $Url -o "$Destination.part"
        if ((Get-FileHash -LiteralPath "$Destination.part").Hash -ne $Hash) { throw "Checksum: $Url" }
        Move-Item -LiteralPath "$Destination.part" -Destination $Destination
    }
    if ((Get-FileHash -LiteralPath $Destination).Hash -ne $Hash) { throw "Checksum: $Destination" }
}
