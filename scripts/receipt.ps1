param([string]$Destination)
. "$PSScriptRoot/toolchain.ps1"
if (-not $Destination) { $Destination=Join-Path $local 'build-receipt.json' }
$bins=[ordered]@{}
function Digest([string]$file){(Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()}
foreach ($variant in 'cpu','cuda') {
    $profileData = Get-Content -Raw "$local/profiles/$variant.json"|ConvertFrom-Json -AsHashtable
    foreach($tool in $profileData.tools.Keys) {
        $entry=$profileData.tools[$tool]
        $actual=Digest $entry.path
        if($actual -ne $entry.sha256){throw "Changed executable: $variant $tool"}
        $bins["$variant/$tool"]=[ordered]@{file=[IO.Path]::GetFileName($entry.path);version=$entry.version;sha256=$actual}
    }
}
$bins['app']=[ordered]@{file='obliqforge-reconstruct.exe';sha256=(Digest "$repo/out/build/obliqforge-reconstruct.exe")}
$bins['qtcore']=[ordered]@{file='Qt6Core.dll';version='6.8.5';sha256=(Digest "$local/qt/install/bin/Qt6Core.dll")}
$patches=[ordered]@{}
foreach($p in Get-ChildItem "$repo/patches" -Filter *.patch -Recurse){
    $path=[IO.Path]::GetRelativePath($repo,$p.FullName).Replace('\','/')
    $patches[$path]=Digest $p.FullName
}
$doc=[ordered]@{schema=1;platform='Windows x64, Ninja Release';adapter='colmap-3.12.6_openmvs-2.4.0-boost/2';
    build_tools=[ordered]@{app_cmake='4.3.1-msvc1';ninja='1.13.2';windows_sdk='10.0.26100.0';app_msvc='19.44.35229';openmvs_cmake='3.31.8';openmvs_msvc='19.50.35739'};
    licenses=[ordered]@{app='AGPL-3.0-or-later';qtcore='LGPLv3 or applicable GPL terms; bundled components separately';colmap='BSD-3-Clause plus third-party notices, CPU VLFeat only';openmvs='AGPL-3.0-or-later with attribution terms, bundled components separately';blender='GPLv3 as a whole';fixture='CC-BY-4.0'};
    qt=[ordered]@{version='6.8.5';source='https://download.qt.io/archive/qt/6.8/6.8.5/submodules/qtbase-everywhere-opensource-src-6.8.5.tar.xz';sha256='fc95010e94d8b1ec342eda9281fd278d5f096cf9ad8f1a0adfba9575438b0abc';compiler='MSVC 19.44.35229';recipe='scripts/qt.ps1'};
    colmap=[ordered]@{version='3.12.6';source='https://github.com/colmap/colmap';commit='4d5b60e19ad268072adaf1267d21fa38a9a828ca';compiler='MSVC 19.44.35229';depends='dependencies/colmap-packages.json';recipe='scripts/colmap.ps1';gpu=$false;download=$false};
    openmvs=[ordered]@{version='2.4.0';source='https://github.com/cdcseacave/openMVS';commit='58117204c86bbb11a0b25b26a8987676cf11274d';recipe='scripts/openmvs-build.ps1';build_lock='dependencies/openmvs/profile.lock.json';nvcc='13.2.51';cuda_arch=86};
    fixture='dependencies/fixture-buddha.json';
    validation=[ordered]@{script='tests/e2e/check_master.py';sha256=(Digest "$repo/tests/e2e/check_master.py");fixture_manifest_sha256=(Digest "$repo/dependencies/fixture-buddha.json")};
    patch_sha256=$patches;executables=$bins}
$doc|ConvertTo-Json -Depth 8|Set-Content -LiteralPath $Destination -Encoding utf8NoBOM
Write-Host "Build receipt $Destination"
