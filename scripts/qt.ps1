param([int]$Jobs=3)
. "$PSScriptRoot/toolchain.ps1"
Use-Compiler
$qt = Join-Path $local 'qt'
$url = 'https://download.qt.io/archive/qt/6.8/6.8.5/submodules/qtbase-everywhere-opensource-src-6.8.5.tar.xz'
Get-VerifiedFile $url fc95010e94d8b1ec342eda9281fd278d5f096cf9ad8f1a0adfba9575438b0abc "$qt/src.tar.xz"
$src = "$qt/qtbase-everywhere-src-6.8.5"
if (-not (Test-Path "$src/CMakeLists.txt")) { & tar -xf "$qt/src.tar.xz" -C $qt }
& cmake -S $src -B "$qt/build" -G Ninja -DCMAKE_BUILD_TYPE=Release "-DCMAKE_INSTALL_PREFIX=$qt/install" -DQT_BUILD_EXAMPLES=OFF -DQT_BUILD_TESTS=OFF -DQT_FEATURE_gui=OFF -DQT_FEATURE_network=OFF -DQT_FEATURE_dbus=OFF -DQT_FEATURE_sql=OFF -DQT_FEATURE_xml=OFF -DQT_FEATURE_testlib=OFF -DQT_FEATURE_printsupport=OFF -DQT_FEATURE_opengl=OFF -DQT_BUILD_DOCS=OFF
& cmake --build "$qt/build" --parallel $Jobs
& cmake --install "$qt/build"
