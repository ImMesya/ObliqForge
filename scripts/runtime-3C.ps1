#Requires -Version 7.2
param([Parameter(Mandatory)][string]$MaskBackendRoot)
. "$PSScriptRoot/toolchain.ps1"
$runtime="$local/runtime-3C"
if(Test-Path -LiteralPath "$runtime/config.json"){throw 'Existing3C runtime preserved; use its existing configuration'}
$config=Get-Content "$local/runtime-3B1/config.json" -Raw|ConvertFrom-Json -AsHashtable
$config.runtime_dir=$runtime
$config.staging_root="$local/staging-3C"
$config.mask_transfer_root="$local/mask-transfers-3C"
$config.mask_export_root="$local/exports-3C"
$config.write_roots+=@("$local/projects-3C",$config.mask_export_root)
$config.read_roots+=@("$local/fixtures-3C",$config.mask_transfer_root,$config.mask_export_root)
foreach($dir in @($runtime,$config.staging_root,$config.mask_transfer_root)+$config.read_roots+$config.write_roots){[void][IO.Directory]::CreateDirectory($dir)}
$profiles="$local/profiles-3C/$([guid]::NewGuid())"
[void][IO.Directory]::CreateDirectory($profiles)
foreach($mode in 'cpu','cuda'){
    $base=$config.profiles["$mode-roi-off-v1"]
    if((Get-FileHash -LiteralPath $base.path).Hash.ToLowerInvariant() -ne $base.sha256){throw 'Original profile changed'}
    $profile=Get-Content -LiteralPath $base.path -Raw|ConvertFrom-Json -AsHashtable
    $profile.base_profile_sha256=$base.sha256
    $profile.adapter='colmap-3.12.6_openmvs-2.4.0-boost/4'
    $profile.profile_id="$mode-masks-v1"
    $profile.photo_mask_policy='photo-masks-raw-inverse-exif-camera-nn/1'
    $profile.postprocess_dmaps=0
    $receipt="$MaskBackendRoot/receipts/$mode/binaries.json"
    $binaries=Get-Content -LiteralPath $receipt -Raw|ConvertFrom-Json -AsHashtable
    if($binaries.policy -ne 'openmvs-photo-mask-local-label/1'){throw 'Incorrect mask backend policy'}
    $profile.engine_receipt_sha256=(Get-FileHash -LiteralPath $receipt).Hash.ToLowerInvariant()
    foreach($tool in 'InterfaceCOLMAP','DensifyPointCloud','ReconstructMesh','TextureMesh'){
        $path=[IO.Path]::GetFullPath("$MaskBackendRoot/bin/$mode/$tool.exe")
        $sha=(Get-FileHash -LiteralPath $path).Hash.ToLowerInvariant()
        $registered=@($binaries.files|Where-Object name -eq "$tool.exe")
        if($registered.Count -ne 1 -or $registered[0].sha256 -ne $sha){throw "Backend receipt mismatch: $tool"}
        $profile.tools[$tool]=@{path=$path;sha256=$sha;version="OpenMVS2.4.0 + preserved patches + explicit texture mask label3C ($mode)";runtime_dirs=@([IO.Path]::GetDirectoryName($path))}
    }
    $profilePath="$profiles/$mode-masks-v1.json"
    $profile|ConvertTo-Json -Depth 50|Set-Content -LiteralPath $profilePath -Encoding utf8NoBOM
    $config.profiles["$mode-masks-v1"]=@{path=$profilePath;sha256=(Get-FileHash -LiteralPath $profilePath).Hash.ToLowerInvariant();qualification_status='candidate'}
}
# Preserve the existing processing package and all historical qualification records.
$config|ConvertTo-Json -Depth 100|Set-Content -LiteralPath "$runtime/config.json" -Encoding utf8NoBOM
@{state='prepared';profiles=$profiles;configuration="$runtime/config.json";created_utc=[datetime]::UtcNow.ToString('o');backend_root=$MaskBackendRoot}|ConvertTo-Json -Depth 10|Set-Content "$runtime/preparation-receipt.json" -Encoding utf8NoBOM
Write-Output "$runtime/config.json"
