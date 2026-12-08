param([int]$Jobs=3)
. "$PSScriptRoot/toolchain.ps1"
Use-Compiler
$root = Join-Path $local 'colmap'
$src = Join-Path $root 'src'
$prefix = Join-Path $root 'cpu-deps'
$lib = Join-Path $prefix 'Library'
$commit = '4d5b60e19ad268072adaf1267d21fa38a9a828ca'
Write-Host "Source: https://github.com/colmap/colmap.git @ $commit"
if (-not (Test-Path "$src/.git")) {
    & git -c advice.detachedHead=false clone --depth 1 --branch 3.12.6 https://github.com/colmap/colmap.git $src
}
if ((& git -C $src rev-parse HEAD) -ne $commit) { throw 'Unexpected COLMAP checkout' }
$patch = Join-Path $repo 'patches/colmap-cpu.patch'
$applied = & git -C $src diff --name-only
if (-not $applied) { & git -C $src apply --ignore-space-change $patch }
else { & git -C $src apply --reverse --check --ignore-space-change $patch }
$packages = @(Get-Content "$repo/dependencies/colmap-packages.json" -Raw | ConvertFrom-Json)
if (-not (Test-Path "$prefix/conda-meta/history")) {
    $bootstrap = Join-Path $local 'bootstrap'
    $tar = Join-Path $bootstrap 'micromamba-2.3.3-0.tar.bz2'
    Get-VerifiedFile https://conda.anaconda.org/conda-forge/win-64/micromamba-2.3.3-0.tar.bz2 df531329cb3dd59d93f569bb597c715cc8ac239144718b5c530ca325d5d2e42d $tar
    & tar -xf $tar -C $bootstrap Library/bin/micromamba.exe
    $lines = @('@EXPLICIT')
    foreach ($pkg in $packages) {
        $archive = Join-Path "$root/archives" ([uri]$pkg.url).Segments[-1]
        Get-VerifiedFile $pkg.url $pkg.sha256 $archive
        $lines += ([uri]$archive).AbsoluteUri + '#' + $pkg.md5
    }
    $lines | Set-Content -Encoding ascii "$root/explicit.txt"
    $privateHome = Join-Path $root 'mamba-home'
    New-Item -ItemType Directory -Force $privateHome | Out-Null
    $setup = [Diagnostics.ProcessStartInfo]::new()
    $setup.FileName = "$bootstrap/Library/bin/micromamba.exe"
    $setup.UseShellExecute = $false
    $setup.Environment['MAMBA_ROOT_PREFIX'] = Join-Path $local 'conda'
    $setup.Environment['CONDA_REGISTER_ENVS'] = 'false'
    $setup.Environment['USERPROFILE'] = $privateHome
    $setup.Environment['HOME'] = $privateHome
    foreach ($arg in @('create','--no-rc','--offline','-y','-p',$prefix,'-f',"$root/explicit.txt")) { $setup.ArgumentList.Add($arg) }
    $process = [Diagnostics.Process]::Start($setup)
    $process.WaitForExit()
    if ($process.ExitCode) { throw "micromamba exited with $($process.ExitCode)" }
}
foreach ($pkg in $packages) {
    $record = "$prefix/conda-meta/$($pkg.name)-$($pkg.version)-$($pkg.build).json"
    if (-not (Test-Path $record)) { throw "Missing dependency: $($pkg.name)" }
    $meta = Get-Content $record -Raw | ConvertFrom-Json -AsHashtable
    if ($meta['sha256']) {
        if ($meta['sha256'] -ne $pkg.sha256) { throw "Dependency mismatch: $($pkg.name)" }
    } else {
        # Explicit local-file transactions retain MD5 in conda-meta; verify the retained archive.
        $archive = Join-Path "$root/archives" ([uri]$pkg.url).Segments[-1]
        if ((Get-FileHash -LiteralPath $archive).Hash -ne $pkg.sha256) { throw "Archive mismatch: $($pkg.name)" }
    }
}
$env:PATH = "$lib/bin;$env:PATH"
$pose = 'f119951fca625133112acde48daffa5f20eba451'
Get-VerifiedFile "https://codeload.github.com/PoseLib/PoseLib/zip/$pose" 3faa27d9d1f6ae7cc47602a66c10ac6f64457bc65a959d1880947d3b3bfe1ed1 "$root/poselib.zip"
if (-not (Test-Path "$root/PoseLib-$pose/CMakeLists.txt")) { & tar -xf "$root/poselib.zip" -C $root }
& cmake -S $src -B "$root/build" -G Ninja -DCMAKE_BUILD_TYPE=Release "-DCMAKE_POLICY_VERSION_MINIMUM=3.5" "-DCMAKE_PREFIX_PATH=$lib" "-DCMAKE_INSTALL_PREFIX=$root/install" "-DFETCHCONTENT_SOURCE_DIR_POSELIB=$root/PoseLib-$pose" -DFETCHCONTENT_FULLY_DISCONNECTED=ON -DFETCH_FAISS=OFF -DCUDA_ENABLED=OFF -DGUI_ENABLED=OFF -DOPENGL_ENABLED=OFF -DCGAL_ENABLED=OFF -DLSD_ENABLED=OFF -DDOWNLOAD_ENABLED=OFF -DIPO_ENABLED=OFF -DBOOST_STATIC=OFF -DCMAKE_CXX_FLAGS=-DNOMINMAX
& cmake --build "$root/build" --target colmap_main --parallel $Jobs
