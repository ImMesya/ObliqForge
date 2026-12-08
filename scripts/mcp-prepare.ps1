param([switch]$Download, [string]$Python = 'python')
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$root = Split-Path $PSScriptRoot
$lockPath = Join-Path $root 'dependencies/mcp-win64-py312.json'
$lock = Get-Content -Raw -LiteralPath $lockPath | ConvertFrom-Json
$base = Join-Path $root '.local/mcp'
$cache = Join-Path $base 'wheels'
$venv = Join-Path $base 'venv'
$interpreter = Join-Path $venv 'Scripts/python.exe'
$hostInfo = & $Python -I -c 'import sys,struct; print(str(sys.version_info.major)+"."+str(sys.version_info.minor)+"/"+str(struct.calcsize("P")*8))'
if ($hostInfo -ne '3.12/64') { throw 'This wheel lock requires Python 3.12 x64' }
New-Item -ItemType Directory -Force -Path $cache | Out-Null
foreach ($package in $lock.packages) {
    $target = Join-Path $cache $package.filename
    if (-not (Test-Path -LiteralPath $target)) {
        if (-not $Download) { throw "Missing $($package.filename); rerun this explicit setup command with -Download" }
        $uri = [uri]$package.url
        if ($uri.Scheme -ne 'https' -or $uri.Host -ne 'files.pythonhosted.org') { throw 'Unexpected package source' }
        Write-Host "$($package.name)==$($package.version) $($package.url) SHA256=$($package.sha256)"
        $partial = "$target.$([guid]::NewGuid()).download"
        Invoke-WebRequest -Uri $uri -OutFile $partial
        if ((Get-FileHash -LiteralPath $partial).Hash -ine $package.sha256) { throw "Hash mismatch: $partial" }
        Move-Item -LiteralPath $partial -Destination $target
    }
    if ((Get-FileHash -LiteralPath $target).Hash -ine $package.sha256) { throw "Hash mismatch: $target" }
}
if (-not (Test-Path -LiteralPath $interpreter)) { & $Python -I -m venv $venv }
& $interpreter -I -m pip --isolated --disable-pip-version-check install --no-index --only-binary :all: --find-links $cache --require-hashes -r (Join-Path $root 'dependencies/mcp-requirements.txt')
& $interpreter -I -m pip --isolated --disable-pip-version-check check
& $interpreter -I -c 'import mcp,websockets,importlib.metadata as m; print("MCP="+m.version("mcp")+" websockets="+websockets.__version__)'
$receipt = [ordered]@{schema_version=1;lock_sha256=(Get-FileHash $lockPath).Hash.ToLowerInvariant();python=$interpreter;prepared_utc=[datetime]::UtcNow.ToString('o');download_requested=[bool]$Download}
$receipt | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $base ('setup-'+[guid]::NewGuid()+'.json')) -Encoding utf8
