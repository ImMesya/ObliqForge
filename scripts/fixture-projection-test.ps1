#Requires -Version 7.2
param([Parameter(Mandatory)][Alias("Profile")][string]$ProfilePath)
. (Join-Path $PSScriptRoot 'toolchain.ps1')
Use-Compiler
$profilePath = (Resolve-Path -LiteralPath $ProfilePath).Path
$testRoot = Join-Path $repo ('.local/fixture/projection-tests/' + [guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($testRoot)
$qt = Join-Path $repo '.local/qt/install'
$src = Join-Path $repo 'src/qualification'
Push-Location $testRoot
try {
    & cl /nologo /MD /EHsc /utf-8 /std:c++20 /permissive- /Zc:__cplusplus "/I$qt/include" "/I$qt/include/QtCore" "/I$src" (Join-Path $PSScriptRoot 'fixture-projection-test.cpp') (Join-Path $src 'projections.cpp') (Join-Path $src 'run.cpp') (Join-Path $src 'profiles.cpp') /link "/LIBPATH:$qt/lib" Qt6Core.lib /OUT:projection-test.exe
    Add-Type -AssemblyName System.Drawing
    $bmp = [Drawing.Bitmap]::new(128,96)
    try { $bmp.Save((Join-Path $testRoot 'pattern.png'), [Drawing.Imaging.ImageFormat]::Png) } finally { $bmp.Dispose() }
    $env:PATH = "$qt/bin;$env:PATH"
    & ./projection-test.exe $testRoot $profilePath
    Write-Output "Projection report: $testRoot/report.json"
} finally { Pop-Location }
