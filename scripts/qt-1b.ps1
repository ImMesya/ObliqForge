#Requires -Version 7.2
param([ValidateRange(1,3)][int]$Jobs=3,[switch]$PrepareOnly)
. "$PSScriptRoot/toolchain.ps1"
Use-Compiler
$qt1b=Join-Path $local 'qt-1b'
$install=Join-Path $qt1b 'install'
$lock=Get-Content -Raw -LiteralPath "$repo/dependencies/qt-1b.lock.json"|ConvertFrom-Json
[void][IO.Directory]::CreateDirectory("$qt1b/downloads")
foreach($module in $lock.modules){
    $archive="$qt1b/downloads/$($module.name)-6.8.5.tar.xz"
    if($module.name -eq 'qtbase' -and -not(Test-Path -LiteralPath $archive) -and (Test-Path -LiteralPath "$local/qt/src.tar.xz")){
        Copy-Item -LiteralPath "$local/qt/src.tar.xz" -Destination $archive
    }
    Get-VerifiedFile $module.url $module.sha256 $archive
    $src="$qt1b/$($module.name)-everywhere-src-6.8.5"
    if(-not(Test-Path -LiteralPath "$src/CMakeLists.txt")){& tar -xf $archive -C $qt1b}
}
if($PrepareOnly){return}
foreach($module in $lock.modules){
    $name=$module.name
    $src="$qt1b/$name-everywhere-src-6.8.5"
    $build="$qt1b/build-$name"
    $options=@('-G','Ninja','-DCMAKE_BUILD_TYPE=Release',"-DCMAKE_INSTALL_PREFIX=$install",'-DQT_BUILD_EXAMPLES=OFF','-DQT_BUILD_TESTS=OFF','-DQT_BUILD_DOCS=OFF')
    if($name -eq 'qtbase'){
        $options+=@('-DQT_FEATURE_gui=ON','-DQT_FEATURE_network=ON','-DQT_FEATURE_sql=ON','-DQT_FEATURE_opengl=ON','-DQT_FEATURE_concurrent=ON','-DQT_FEATURE_testlib=ON','-DQT_FEATURE_widgets=OFF','-DQT_FEATURE_printsupport=OFF','-DQT_FEATURE_dbus=OFF','-DQT_FEATURE_openssl=OFF')
    }else{
        $options+="-DCMAKE_PREFIX_PATH=$install"
    }
    if($name -eq 'qtquick3d'){$options+='-DQT_FEATURE_quick3d_assimp=OFF'}
    & cmake -S $src -B $build @options
    & cmake --build $build --parallel $Jobs
    & cmake --install $build
}
$files=Get-ChildItem -LiteralPath "$install/bin" -Filter *.dll|ForEach-Object{[ordered]@{name=$_.Name;sha256=(Get-FileHash -LiteralPath $_.FullName).Hash.ToLowerInvariant()}}
@{schema_version=1;qt='6.8.5';source_lock_sha256=(Get-FileHash "$repo/dependencies/qt-1b.lock.json").Hash.ToLowerInvariant();files=@($files)}|ConvertTo-Json -Depth 6|Set-Content -LiteralPath "$qt1b/build-receipt.json" -Encoding utf8NoBOM
