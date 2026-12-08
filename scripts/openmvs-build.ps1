[CmdletBinding()]
param(
    [Alias('Profile')][ValidateSet('cpu','cuda')][string]$Variant = 'cpu',
    [ValidateRange(1,16)][int]$Jobs = 3,
    [switch]$SideBySide
)
$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot
$base = Join-Path $project '.local/openmvs'
$work = if ($SideBySide) { Join-Path $base 'color-diagnostic' } else { $base }
$deps = Join-Path $base 'deps/Library'
$cuda = Join-Path $base 'cuda'
$source = Join-Path $work 'src'
$profileLock = Get-Content -Raw "$project/dependencies/openmvs/profile.lock.json" | ConvertFrom-Json
$build = Join-Path $work "build-$Variant"
$out = Join-Path $work "bin/$Variant"
$locator = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio/Installer/vswhere.exe'
$vs = & $locator -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
$vcvars = Join-Path $vs 'VC/Auxiliary/Build/vcvarsall.bat'
$compilerEnvironment = & cmd.exe /d /c "call `"$vcvars`" x64 -vcvars_ver=14.50 >nul && set"
if ($LASTEXITCODE) { throw 'MSVC v14.50 x64 developer environment is required.' }
foreach ($line in $compilerEnvironment) {
    $split = $line.IndexOf('=')
    if ($split -gt 0) { [Environment]::SetEnvironmentVariable($line.Substring(0,$split),$line.Substring($split+1),'Process') }
}
if ($env:VCToolsVersion.Trim() -ne $profileLock.toolchain.vc_tools) {
    throw "Use the pinned MSVC tools $($profileLock.toolchain.vc_tools). Found $env:VCToolsVersion."
}
Remove-Item Env:VCPKG_ROOT -ErrorAction SilentlyContinue
$env:PATH = "$deps/bin;$env:PATH"
$env:PKG_CONFIG_PATH = "$deps/lib/pkgconfig"
$cmake = Join-Path $deps 'bin/cmake.exe'
$config = @('-S',$source,'-B',$build,'-G','Ninja','-DCMAKE_BUILD_TYPE=Release',
    '-DCMAKE_TOOLCHAIN_FILE:FILEPATH=',
    "-DCMAKE_INSTALL_PREFIX=$work/install-$Variant",
    "-DCMAKE_PREFIX_PATH=$deps","-DOpenCV_DIR=$deps/cmake/x64/vc17/lib","-DVCG_DIR=$base/vcg",
    "-DCMAKE_MAKE_PROGRAM=$deps/bin/ninja.exe",
    '-DOpenMVS_BUILD_VIEWER=OFF','-DOpenMVS_USE_BREAKPAD=OFF','-DOpenMVS_USE_PYTHON=OFF',
    '-DOpenMVS_USE_CERES=OFF','-DOpenMVS_ENABLE_IPO=OFF','-DOpenMVS_USE_OPENMP=ON')
if ($Variant -eq 'cuda') {
    $env:CUDA_PATH = $cuda
    $env:PATH = "$cuda/bin;$cuda/bin/x64;$env:PATH"
    $version = & "$cuda/bin/nvcc.exe" --version
    if ($LASTEXITCODE -or !(($version -join ' ').Contains("V$($profileLock.toolchain.nvcc)"))) {
        throw "Expected CUDA compiler $($profileLock.toolchain.nvcc) in $cuda."
    }
    $config += @('-DOpenMVS_USE_CUDA=ON','-DCMAKE_CUDA_ARCHITECTURES=86',
        "-DCMAKE_CUDA_COMPILER=$cuda/bin/nvcc.exe","-DCUDAToolkit_ROOT=$cuda")
} else {
    $config += '-DOpenMVS_USE_CUDA=OFF'
}
& $cmake @config
if ($LASTEXITCODE) { throw "OpenMVS $Variant configure failed." }
$targets = 'InterfaceCOLMAP','DensifyPointCloud','ReconstructMesh','TextureMesh'
& $cmake --build $build --parallel $Jobs --target @targets
if ($LASTEXITCODE) { throw "OpenMVS $Variant build failed." }
if ($Variant -eq 'cpu') {
    $checks = New-Item -ItemType Directory -Force "$work/receipts/$Variant"
    $sampler = Join-Path $checks.FullName 'check-color-sampler'
    $flags = @('/nologo','/std:c++latest','/Zc:__cplusplus','/EHsc','/MD','/O2','/DNDEBUG',
        '/DBOOST_ALL_NO_LIB','/DBOOST_ALL_DYN_LINK','/D_CRT_SECURE_NO_WARNINGS',
        "/I$source","/I$build","/I$deps/include","/I$deps/include/eigen3",
        "$project/dependencies/openmvs/check-color-sampler.cpp","/Fo$sampler.obj","/Fe$sampler.exe",
        '/link',"/LIBPATH:$deps/lib",'opencv_core4110.lib','boost_serialization.lib')
    & cl.exe @flags
    if ($LASTEXITCODE) { throw 'Cannot build OpenMVS RGB interpolation regression check.' }
    & "$sampler.exe" > "$sampler.txt"
    if ($LASTEXITCODE) { throw "OpenMVS color sampler regression: $sampler.txt" }
}
New-Item -ItemType Directory -Force $out | Out-Null
foreach ($target in $targets) {
    $exe = @(Get-ChildItem -LiteralPath $build -Filter "$target.exe" -Recurse -File)
    if ($exe.Count -ne 1) { throw "Expected one executable for $target." }
    Copy-Item -LiteralPath $exe[0].FullName -Destination $out
}
& (Join-Path $PSScriptRoot 'openmvs-stage.ps1') -Profile $Variant -SideBySide:$SideBySide
