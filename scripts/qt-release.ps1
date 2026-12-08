#Requires -Version 7.2
param(
    [Parameter(Mandatory)][string]$SdkDirectory,
    [ValidateRange(1, 16)][int]$Jobs = 3,
    [string]$ArchiveDirectory
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$root = Split-Path $PSScriptRoot
$sdk = [IO.Path]::GetFullPath($SdkDirectory)
$prefix = Join-Path $sdk 'install'
$lock = Get-Content -Raw -LiteralPath "$root/dependencies/qt-1b.lock.json" | ConvertFrom-Json
if (!$ArchiveDirectory) { $ArchiveDirectory = Join-Path $sdk 'downloads' }
$ArchiveDirectory = [IO.Path]::GetFullPath($ArchiveDirectory)
[void][IO.Directory]::CreateDirectory($ArchiveDirectory)
[void][IO.Directory]::CreateDirectory($sdk)

foreach ($module in $lock.modules) {
    $name = $module.name
    $archive = Join-Path $ArchiveDirectory "$name-6.8.5.tar.xz"
    if (!(Test-Path -LiteralPath $archive)) {
        $temporary = "$archive.part"
        curl --fail --location --silent --show-error --retry 3 $module.url --output $temporary
        if ((Get-FileHash -LiteralPath $temporary).Hash -ne $module.sha256) { throw "Qt source checksum mismatch: $name" }
        Move-Item -LiteralPath $temporary -Destination $archive
    }
    if ((Get-FileHash -LiteralPath $archive).Hash -ne $module.sha256) { throw "Qt source checksum mismatch: $name" }

    $source = Join-Path $sdk "$name-everywhere-src-6.8.5"
    $build = Join-Path $sdk "build-$name"
    if (!(Test-Path -LiteralPath "$source/CMakeLists.txt")) { tar -xf $archive -C $sdk }
    $options = @('-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release', "-DCMAKE_INSTALL_PREFIX=$prefix",
        '-DQT_BUILD_EXAMPLES=OFF', '-DQT_BUILD_TESTS=OFF', '-DQT_BUILD_DOCS=OFF')
    if ($name -eq 'qtbase') {
        $options += @('-DFEATURE_gui=ON', '-DFEATURE_network=ON', '-DFEATURE_sql=ON',
            '-DFEATURE_opengl=ON', '-DFEATURE_concurrent=ON', '-DFEATURE_testlib=ON', '-DFEATURE_brotli=OFF')
        if ($IsWindows) { $options += '-DFEATURE_schannel=ON' }
        if ($IsLinux) {
            $options += @('-DFEATURE_xcb=ON', '-DFEATURE_xkbcommon=ON', '-DFEATURE_xkbcommon_x11=ON',
                '-DFEATURE_openssl=ON')
        }
    } else {
        $options += "-DCMAKE_PREFIX_PATH=$prefix"
    }
    if ($name -eq 'qtquick3d') { $options += '-DFEATURE_quick3d_assimp=OFF' }
    cmake -S $source -B $build @options
    cmake --build $build --parallel $Jobs
    cmake --install $build
    $licenses = Join-Path $prefix "share/obliqforge/licenses/$name"
    [void][IO.Directory]::CreateDirectory($licenses)
    Get-ChildItem -LiteralPath "$source/LICENSES" -File | Copy-Item -Destination $licenses
}
