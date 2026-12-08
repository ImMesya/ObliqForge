[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$WorkRoot,
    [ValidateSet('cpu','cuda')][string]$Variant = 'cpu',
    [ValidateRange(1,4)][int]$Jobs = 2,
    [switch]$PrepareOnly
)
$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot
$base = Join-Path $project '.local/openmvs'
$work = [IO.Path]::GetFullPath($WorkRoot, $project)
$allowed = [IO.Path]::GetFullPath((Join-Path $base 'photo-mask-3c')) + [IO.Path]::DirectorySeparatorChar
if (!$work.StartsWith($allowed, [StringComparison]::OrdinalIgnoreCase)) { throw 'WorkRoot must be a new child of .local/openmvs/photo-mask-3c.' }
$source = Join-Path $work 'src'
$deps = Join-Path $base 'deps/Library'
$cuda = Join-Path $base 'cuda'
$lockPath = Join-Path $project 'dependencies/openmvs/profile.lock.json'
$lock = Get-Content -Raw -LiteralPath $lockPath | ConvertFrom-Json
$sourceLock = $lock.sources | Where-Object folder -eq 'src'
$patchPath = Join-Path $project 'patches/openmvs/04-photo-mask-label-3c.patch'
$newPatchSha = (Get-FileHash -LiteralPath $patchPath).Hash.ToLowerInvariant()

function Run-Git([string[]]$Arguments) {
    & git @Arguments
    if ($LASTEXITCODE) { throw "git failed: $Arguments" }
}
function Hash-Files([string]$Directory) {
    @(Get-ChildItem -LiteralPath $Directory -File -Recurse | Sort-Object FullName | ForEach-Object {
        @{path=[IO.Path]::GetRelativePath($Directory,$_.FullName).Replace('\','/');bytes=$_.Length;sha256=(Get-FileHash -LiteralPath $_.FullName).Hash.ToLowerInvariant()}
    })
}

$preparedReceipt = Join-Path $work 'source-receipt.json'
if (!(Test-Path -LiteralPath $preparedReceipt)) {
    if (Test-Path -LiteralPath $work) { throw "Preserving unrecognized existing work root: $work" }
    New-Item -ItemType Directory -Path $source -Force | Out-Null
    $archive = Join-Path $work 'upstream-source.tar'
    $commit = & git -C "$base/src" rev-parse HEAD
    if ($LASTEXITCODE -or $commit -ne $sourceLock.commit) { throw 'Historical source revision differs from the lock.' }
    Run-Git @('-C',"$base/src",'-c','core.autocrlf=false','archive','--format=tar',"--output=$archive",$sourceLock.commit)
    if ((Get-FileHash -LiteralPath $archive).Hash -ne $sourceLock.archive_sha256) { throw 'Source archive SHA mismatch.' }
    & tar.exe -xf $archive -C $source
    if ($LASTEXITCODE) { throw 'Cannot extract new isolated source.' }
    $patches = [ordered]@{}
    foreach ($patch in $lock.patches) {
        $file = Join-Path $project "patches/openmvs/$($patch.name)"
        if ((Get-FileHash -LiteralPath $file).Hash -ne $patch.sha256) { throw "Historical patch SHA mismatch: $file" }
        Run-Git @('-C',$source,'-c','core.autocrlf=false','apply','--whitespace=error',$file)
        $patches[$patch.name] = $patch.sha256
    }
    foreach ($file in $lock.patched_files) {
        if ((Get-FileHash -LiteralPath (Join-Path $source $file.name)).Hash -ne $file.sha256) { throw "Historical patch replay mismatch: $($file.name)" }
    }
    $texturePath = Join-Path $source 'libs/MVS/SceneTexture.cpp'
    $beforeTexture = (Get-FileHash -LiteralPath $texturePath).Hash.ToLowerInvariant()
    Run-Git @('-C',$source,'-c','core.autocrlf=false','apply','--whitespace=error',$patchPath)
    $patches['04-photo-mask-label-3c.patch'] = $newPatchSha
    $receipt = [ordered]@{schema_version=1;policy='openmvs-photo-mask-local-label/1';source_commit=$sourceLock.commit;source_archive_sha256=$sourceLock.archive_sha256;original_lock_sha256=(Get-FileHash -LiteralPath $lockPath).Hash.ToLowerInvariant();patches_sha256=$patches;scene_texture_before_sha256=$beforeTexture;scene_texture_after_sha256=(Get-FileHash -LiteralPath $texturePath).Hash.ToLowerInvariant();files=(Hash-Files $source)}
    $receipt | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $preparedReceipt -Encoding utf8
} else {
    $receipt = Get-Content -Raw -LiteralPath $preparedReceipt | ConvertFrom-Json
    if ($receipt.patches_sha256.'04-photo-mask-label-3c.patch' -ne $newPatchSha -or $receipt.source_commit -ne $sourceLock.commit) { throw 'Existing isolated source has a different policy; use a new WorkRoot.' }
    foreach ($file in $receipt.files) {
        if ((Get-FileHash -LiteralPath (Join-Path $source $file.path)).Hash -ne $file.sha256) { throw "Isolated source changed: $($file.path)" }
    }
}
if ($PrepareOnly) { Write-Output $preparedReceipt; return }
$build = Join-Path $work "build-$Variant"
$out = Join-Path $work "bin/$Variant"
$receipts = Join-Path $work "receipts/$Variant"
if (Test-Path -LiteralPath $out) { throw 'Binary output already exists; preserving this build.' }

$locator = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio/Installer/vswhere.exe'
$vs = & $locator -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
$vcvars = Join-Path $vs 'VC/Auxiliary/Build/vcvarsall.bat'
$compilerEnvironment = & cmd.exe /d /c "call `"$vcvars`" x64 -vcvars_ver=14.50 >nul && set"
if ($LASTEXITCODE) { throw 'Pinned MSVC developer environment is unavailable.' }
foreach ($line in $compilerEnvironment) {
    $split = $line.IndexOf('=')
    if ($split -gt 0) { [Environment]::SetEnvironmentVariable($line.Substring(0,$split),$line.Substring($split+1),'Process') }
}
if ($env:VCToolsVersion.Trim() -ne $lock.toolchain.vc_tools) { throw 'MSVC version differs from the qualified toolchain.' }
Remove-Item Env:VCPKG_ROOT -ErrorAction SilentlyContinue
$env:PATH = "$deps/bin;$env:PATH"
$env:PKG_CONFIG_PATH = "$deps/lib/pkgconfig"
$cmake = Join-Path $deps 'bin/cmake.exe'
$cacheVariables = [ordered]@{
    CMAKE_BUILD_TYPE='Release'; CMAKE_TOOLCHAIN_FILE=''; CMAKE_INSTALL_PREFIX="$work/install-$Variant";
    CMAKE_PREFIX_PATH=$deps; OpenCV_DIR="$deps/cmake/x64/vc17/lib"; VCG_DIR="$base/vcg";
    CMAKE_MAKE_PROGRAM="$deps/bin/ninja.exe"; OpenMVS_BUILD_VIEWER='OFF'; OpenMVS_USE_BREAKPAD='OFF';
    OpenMVS_USE_PYTHON='OFF'; OpenMVS_USE_CERES='OFF'; OpenMVS_ENABLE_IPO='OFF'; OpenMVS_USE_OPENMP='ON'; OpenMVS_USE_CUDA='OFF'
}
if ($Variant -eq 'cuda') {
    $env:CUDA_PATH = $cuda
    $env:PATH = "$cuda/bin;$cuda/bin/x64;$env:PATH"
    $version = & "$cuda/bin/nvcc.exe" --version
    if ($LASTEXITCODE -or !(($version -join ' ').Contains("V$($lock.toolchain.nvcc)"))) { throw 'CUDA compiler differs from the qualified toolchain.' }
    $cacheVariables.OpenMVS_USE_CUDA='ON'
    $cacheVariables.CMAKE_CUDA_ARCHITECTURES='86'
    $cacheVariables.CMAKE_CUDA_COMPILER="$cuda/bin/nvcc.exe"
    $cacheVariables.CUDAToolkit_ROOT=$cuda
}
$presetFile = Join-Path $work "CMakePresets-$Variant.json"
@{version=6;configurePresets=@(@{name="photo-mask-$Variant";generator='Ninja';binaryDir=$build;cacheVariables=$cacheVariables});buildPresets=@(@{name="photo-mask-$Variant";configurePreset="photo-mask-$Variant";jobs=$Jobs;targets=@('InterfaceCOLMAP','DensifyPointCloud','ReconstructMesh','TextureMesh')})} | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $presetFile -Encoding utf8
# CMake searches presets at the source root. This generated file is private to
# the new build tree and is recorded separately from unchanged upstream inputs.
Copy-Item -LiteralPath $presetFile -Destination (Join-Path $source 'CMakeUserPresets.json')
Push-Location $source
try {
    & $cmake --preset "photo-mask-$Variant"
    if ($LASTEXITCODE) { throw "OpenMVS $Variant configure failed." }
    & $cmake --build --preset "photo-mask-$Variant"
    if ($LASTEXITCODE) { throw "OpenMVS $Variant build failed." }
} finally { Pop-Location }
New-Item -ItemType Directory -Path $out,$receipts -Force | Out-Null
# The old fully resolved DLL closure is immutable and uses the same pinned
# dependencies. Copy it, then replace only the newly compiled executables.
Get-ChildItem -LiteralPath "$base/bin/$Variant" -File | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $out }
foreach ($target in @('InterfaceCOLMAP','DensifyPointCloud','ReconstructMesh','TextureMesh')) {
    $exe = @(Get-ChildItem -LiteralPath $build -Filter "$target.exe" -Recurse -File)
    if ($exe.Count -ne 1) { throw "Expected one new executable: $target" }
    Copy-Item -LiteralPath $exe[0].FullName -Destination $out -Force
}
$dumpbin = Join-Path $vs "VC/Tools/MSVC/$($lock.toolchain.vc_tools)/bin/Hostx64/x64/dumpbin.exe"
$external = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
foreach ($binary in (Get-ChildItem -LiteralPath $out -File | Where-Object Extension -in '.dll','.exe')) {
    $imports = & $dumpbin /nologo /dependents $binary.FullName
    if ($LASTEXITCODE) { throw "Cannot inspect imports: $($binary.Name)" }
    foreach ($line in $imports) {
        if ($line -notmatch '^\s+([\w.-]+\.dll)\s*$') { continue }
        $name = $Matches[1]
        if (Test-Path -LiteralPath (Join-Path $out $name)) { continue }
        if ($name -match '^(api-ms-|ext-ms-)' -or (Test-Path -LiteralPath (Join-Path "$env:SystemRoot/System32" $name))) { [void]$external.Add($name) }
        else { throw "Unresolved binary dependency $name" }
    }
}
Copy-Item -LiteralPath "$base/receipts/$Variant/notices" -Destination $receipts -Recurse
$binaries = [ordered]@{schema_version=3;policy='openmvs-photo-mask-local-label/1';profile=$Variant;source_commit=$sourceLock.commit;source_receipt_sha256=(Get-FileHash -LiteralPath $preparedReceipt).Hash.ToLowerInvariant();preset_sha256=(Get-FileHash -LiteralPath $presetFile).Hash.ToLowerInvariant();patches_sha256=$receipt.patches_sha256;files=@(Get-ChildItem -LiteralPath $out -File | Sort-Object Name | ForEach-Object {@{name=$_.Name;bytes=$_.Length;sha256=(Get-FileHash -LiteralPath $_.FullName).Hash.ToLowerInvariant()}});external_windows_libraries=@($external | Sort-Object);qualification='build only; actual mask/dense device tests recorded separately'}
$binaries | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $receipts 'binaries.json') -Encoding utf8
Write-Output (Join-Path $receipts 'binaries.json')
