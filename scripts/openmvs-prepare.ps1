[CmdletBinding()]
param([switch]$CpuOnly)
$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot
$meta = Join-Path $project 'dependencies/openmvs'
$base = Join-Path $project '.local/openmvs'
$cache = Join-Path $base 'downloads'
New-Item -ItemType Directory -Force $cache,"$base/tools","$base/home" | Out-Null
$lock = Get-Content -Raw "$meta/profile.lock.json" | ConvertFrom-Json

function Fetch-Verified ($url, $sha, $file) {
    Write-Host "GET $url SHA-256 $sha"
    if (!(Test-Path -LiteralPath $file)) {
        & curl.exe --fail --location --silent --show-error --retry 3 $url --output "$file.part"
        if ($LASTEXITCODE) { throw "Download failed: $url" }
        if ((Get-FileHash -LiteralPath "$file.part").Hash -ne $sha) { throw "SHA-256 mismatch: $url" }
        Move-Item -LiteralPath "$file.part" -Destination $file
    } elseif ((Get-FileHash -LiteralPath $file).Hash -ne $sha) { throw "Corrupt cache: $file" }
}
function Run-Git ([string[]]$Arguments) {
    & git @Arguments
    if ($LASTEXITCODE) { throw "git failed: $Arguments" }
}
foreach ($s in $lock.sources) {
    $path = Join-Path $base $s.folder
    Write-Host "SOURCE $($s.url) $($s.commit) SHA-256 (git archive --format=tar) $($s.archive_sha256)"
    if (!(Test-Path -LiteralPath $path)) {
        Run-Git @('init','-q',$path)
        Run-Git @('-C',$path,'config','--local','core.autocrlf','false')
        Run-Git @('-C',$path,'remote','add','origin',$s.url)
        Run-Git @('-C',$path,'fetch','--depth','1','origin',$s.commit)
        Run-Git @('-C',$path,'-c','core.autocrlf=false','checkout','--detach','--quiet',$s.commit)
    }
    $actual = & git -C $path rev-parse HEAD
    if ($actual -ne $s.commit) { throw "Unexpected checkout in $path. Existing files were preserved." }
    $archive = Join-Path $cache "$($s.folder)-source.tar"
    Run-Git @('-C',$path,'-c','core.autocrlf=false','archive','--format=tar',"--output=$archive",$s.commit)
    if ((Get-FileHash $archive).Hash -ne $s.archive_sha256) { throw "Source archive mismatch: $($s.folder)" }
}
$src = Join-Path $base 'src'
foreach ($patch in $lock.patches) {
    $file = Join-Path "$project/patches/openmvs" $patch.name
    if ((Get-FileHash $file).Hash -ne $patch.sha256) { throw "Patch hash mismatch: $file" }
    & git -C $src -c core.autocrlf=false apply --reverse --check $file 2>$null
    if ($LASTEXITCODE) { Run-Git @('-C',$src,'-c','core.autocrlf=false','apply','--whitespace=error',$file) }
}
$modified = @(& git -C $src diff --name-only HEAD)
if (@(Compare-Object @($lock.patched_files.name) $modified).Count) { throw 'Unexpected changes in OpenMVS source checkout.' }
foreach ($file in $lock.patched_files) {
    if ((Get-FileHash -LiteralPath (Join-Path $src $file.name)).Hash -ne $file.sha256) {
        throw "Unexpected contents in $($file.name). Existing files were preserved."
    }
}
if (@(& git -C $src ls-files --others --exclude-standard).Count -or @(& git -C "$base/vcg" status --porcelain).Count) {
    throw 'Unexpected input files in the source tree.'
}
$mambaArchive = Join-Path $cache 'mamba.tar.bz2'
Fetch-Verified $lock.micromamba.url $lock.micromamba.sha256 $mambaArchive
& tar.exe -xf $mambaArchive -C "$base/tools" Library/bin/micromamba.exe
if ($LASTEXITCODE) { throw 'Cannot extract micromamba.' }
$mamba = Join-Path $base 'tools/Library/bin/micromamba.exe'
$env:MAMBA_ROOT_PREFIX = "$base/mamba"
$env:HOME = "$base/home"
$env:USERPROFILE = "$base/home"
$env:CONDA_PKGS_DIRS = "$base/mamba/pkgs"
$env:CONDA_REGISTER_ENVS = 'false'
$packages = Get-Content -Raw "$meta/conda-win64.lock.json" | ConvertFrom-Json
$explicit = @('@EXPLICIT')
foreach ($p in $packages) {
    Write-Host "PACKAGE $($p.url) SHA-256 $($p.sha256)"
    $explicit += "$($p.url)#$($p.sha256)"
}
$explicit | Set-Content -Encoding utf8 "$base/explicit.txt"
$installed = @{}
if (Test-Path "$base/deps/conda-meta") {
    Get-ChildItem "$base/deps/conda-meta" -Filter '*.json' | ForEach-Object {
        $p = Get-Content -Raw -LiteralPath $_.FullName | ConvertFrom-Json
        $installed[$p.name] = $p.sha256
    }
}
if ($installed.Count -ne $packages.Count -or @($packages | Where-Object { $installed[$_.name] -ne $_.sha256 }).Count) {
    if ($installed.Count) { throw "Existing dependency prefix differs from the lock. Preserved $base/deps." }
    & $mamba --no-rc create -y -p "$base/deps" -f "$base/explicit.txt"
    if ($LASTEXITCODE) { throw 'Cannot install SHA-256 locked build dependencies.' }
}
if (!$CpuOnly) {
    $cuda = Join-Path $base 'cuda'
    New-Item -ItemType Directory -Force $cuda | Out-Null
    foreach ($component in (Get-Content -Raw "$meta/cuda-13.2.0-win64.json" | ConvertFrom-Json)) {
        $zip = Join-Path $cache "$($component.name).zip"
        Fetch-Verified $component.url $component.sha256 $zip
        $unpacked = New-Item -ItemType Directory -Force "$cache/$($component.name)-unpacked"
        & tar.exe -xf $zip --strip-components 1 -C $unpacked.FullName
        if ($LASTEXITCODE) { throw "Cannot extract $zip." }
        # Keep each component's unmodified license in its unpacked tree.
        Get-ChildItem -LiteralPath $unpacked.FullName | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $cuda -Force -Recurse }
    }
}
Write-Host "Prepared OpenMVS build inputs in $base."
