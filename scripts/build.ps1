param([int]$Jobs=3)
. "$PSScriptRoot/toolchain.ps1"
Use-Compiler
Push-Location $repo
try {
    & cmake --preset win-x64
    & cmake --build --preset win-x64 --parallel $Jobs
    Copy-Item "$local/qt/install/bin/Qt6Core.dll" "$repo/out/build/Qt6Core.dll" -Force
    & ctest --preset win-x64 -R 'invalid_arguments|failure_reports'
} finally { Pop-Location }
