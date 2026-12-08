param([ValidateSet('cpu','cuda')][string]$Variant='cpu',
      [string]$Blender = 'C:/Program Files (x86)/Steam/steamapps/common/Blender/blender.exe')
. "$PSScriptRoot/toolchain.ps1"
$colmap = Join-Path $local 'colmap/build/src/colmap/exe/colmap.exe'
$mvs = Join-Path $local "openmvs/bin/$Variant"
$runtime = Join-Path $local 'colmap/cpu-deps/Library/bin'
$profiles = Join-Path $local 'profiles'
$logDir = Join-Path $profiles ("probes/$Variant-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$buildRecord = Join-Path $local "openmvs/receipts/$Variant/binaries.json"
$build = Get-Content -Raw -LiteralPath $buildRecord | ConvertFrom-Json -AsHashtable
if ($build['source_commit'] -ne '58117204c86bbb11a0b25b26a8987676cf11274d' -or -not $build['patches_sha256']) {
    throw 'OpenMVS receipt requires the color-corrected source build'
}
$patches = @(Get-ChildItem -LiteralPath "$repo/patches/openmvs" -File -Filter '*.patch')
if ($patches.Count -lt 3) { throw 'Sampler fix missing' }
foreach ($p in $patches) {
    if ($build['patches_sha256'][$p.Name] -ne (Get-FileHash $p.FullName).Hash) { throw "Patch mismatch: $($p.Name)" }
}
foreach ($entry in $build['files']) {
    if ((Get-FileHash -LiteralPath (Join-Path $mvs $entry.name)).Hash -ne $entry.sha256) { throw "Changed staged file: $($entry.name)" }
}
$tools = [ordered]@{}
function Probe([string]$Name, [string]$Exe, [string[]]$Arguments, [string[]]$Flags, [int[]]$Allowed, [string[]]$Runtime) {
    $info = [Diagnostics.ProcessStartInfo]::new()
    $info.FileName = $Exe
    $info.WorkingDirectory = $logDir
    $info.UseShellExecute = $false
    $info.RedirectStandardError = $true
    $info.RedirectStandardOutput = $true
    $info.CreateNoWindow = $true
    foreach($arg in $Arguments) { $info.ArgumentList.Add($arg) }
    $info.Environment['PATH'] = ($Runtime + $env:PATH) -join ';'
    $proc = [Diagnostics.Process]::Start($info)
    $readOut = $proc.StandardOutput.ReadToEndAsync()
    $readErr = $proc.StandardError.ReadToEndAsync()
    if (-not $proc.WaitForExit(30000)) { $proc.Kill($true); throw "Probe timed out: $Name" }
    $message = $readOut.Result + $readErr.Result
    if ($Name -in 'InterfaceCOLMAP','DensifyPointCloud','ReconstructMesh','TextureMesh') {
        foreach ($native in Get-ChildItem -LiteralPath $logDir -Filter "$Name-*.log") {
            $message += [IO.File]::ReadAllText($native.FullName)
        }
    }
    $message | Set-Content -LiteralPath "$logDir/$Name.txt" -Encoding utf8NoBOM
    if ($Allowed -notcontains $proc.ExitCode) { throw "$Name exit $($proc.ExitCode); see $logDir" }
    foreach ($flag in $Flags) { if (-not $message.Contains($flag)) { throw "$Name missing $flag; see $logDir" } }
    return $message
}
function Tool([string]$Key,[string]$Exe,[string]$Version,[string[]]$Runtime) {
    $tools[$Key]=[ordered]@{path=(Resolve-Path $Exe).Path;sha256=(Get-FileHash $Exe).Hash.ToLowerInvariant();version=$Version;runtime_dirs=@($Runtime)}
}
$help = Probe 'colmap' $colmap @('-h') @('3.12.6') @(0) @($runtime)
$commands = [ordered]@{
    feature_extractor=@('SiftExtraction.use_gpu','SiftExtraction.num_threads','SiftExtraction.max_image_size','image_path','database_path')
    exhaustive_matcher=@('SiftMatching.use_gpu','SiftMatching.num_threads','database_path')
    mapper=@('Mapper.num_threads','random_seed','output_path')
    image_undistorter=@('max_image_size','input_path','output_type','output_path')
}
foreach ($cmd in $commands.Keys) { $null=Probe $cmd $colmap @($cmd,'-h') $commands[$cmd] @(0) @($runtime) }
Tool colmap $colmap '3.12.6 CPU VLFeat, v143' @($runtime)
$mvsFlags = [ordered]@{
    InterfaceCOLMAP=@('--input-file','--output-file','--image-folder','--binary','--force-points')
    DensifyPointCloud=@('--resolution-level','--max-resolution','--min-resolution','--number-views','--number-views-fuse','--iters','--geometric-iters','--max-threads')
    ReconstructMesh=@('--pointcloud-file','--remove-spurious','--remove-spikes','--close-holes','--smooth')
    TextureMesh=@('--mesh-file','--export-type','--decimate','--close-holes','--max-texture-size','--global-seam-leveling','--local-seam-leveling')
}
foreach ($name in $mvsFlags.Keys) {
    $exe = "$mvs/$name.exe"
    $help=Probe $name $exe @('--help') (@('OpenMVS x64 v2.4.0') + $mvsFlags[$name]) @(0,1) @($mvs)
    if ($name -eq 'DensifyPointCloud' -and $help.Contains('--cuda-device') -ne ($Variant -eq 'cuda')) { throw 'CUDA capability mismatch' }
    Tool $name $exe "OpenMVS 2.4.0 + Boost + seam fix eeedab7 ($Variant)" @($mvs)
}
$help=Probe blender $Blender @('--version') @('Blender 5.2.3') @(0) @()
Tool blender $Blender '5.2.3 LTS' @()
[ordered]@{adapter='colmap-3.12.6_openmvs-2.4.0-boost/2';cuda_capable=($Variant -eq 'cuda');
    engine_receipt_sha256=(Get-FileHash $buildRecord).Hash.ToLowerInvariant();
    probe_dir=$logDir;tools=$tools} |ConvertTo-Json -Depth 5 |Set-Content "$logDir/profile.json" -Encoding utf8NoBOM
Copy-Item -LiteralPath "$logDir/profile.json" -Destination "$profiles/$Variant.json" -Force
Write-Host "Qualified $profiles/$Variant.json"
