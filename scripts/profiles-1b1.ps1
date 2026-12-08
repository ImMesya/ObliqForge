#Requires -Version 7.2
param([string]$OutputDirectory,[string]$RuntimeDirectory)
. "$PSScriptRoot/toolchain.ps1"
if(-not $OutputDirectory){$OutputDirectory="$local/profiles-1b1/$([guid]::NewGuid())"}
if(-not $RuntimeDirectory){$RuntimeDirectory="$local/runtime-1b1"}
if(Test-Path -LiteralPath $OutputDirectory){throw 'Use a new profile directory'}
if(Test-Path -LiteralPath "$RuntimeDirectory/config.json"){throw 'Existing runtime configuration is preserved'}
[void][IO.Directory]::CreateDirectory($OutputDirectory)
[void][IO.Directory]::CreateDirectory($RuntimeDirectory)
$oldConfig=Get-Content -Raw "$local/runtime-1b/config.json"|ConvertFrom-Json -AsHashtable
$config=[ordered]@{schema_version=1;runtime_dir=[IO.Path]::GetFullPath($RuntimeDirectory);staging_root="$local/staging-1b1";
    read_roots=@($oldConfig.read_roots);write_roots=@("$local/projects-1b1");minimum_free_bytes=2147483648;
    profiles=[ordered]@{};recommended_profiles=@();qualification_1a=$oldConfig.qualification_1a;validator_sha256=$oldConfig.validator_sha256}
[void][IO.Directory]::CreateDirectory($config.staging_root)
[void][IO.Directory]::CreateDirectory($config.write_roots[0])
$records=@()
foreach($mode in 'cpu','cuda') {
    $old=$oldConfig.profiles[$mode]
    if((Get-FileHash -LiteralPath $old.path).Hash -ne $old.sha256){throw 'Historical profile changed'}
    $config.profiles[$mode]=$old
    $profile=Get-Content -Raw -LiteralPath $old.path|ConvertFrom-Json -AsHashtable
    foreach($tool in $profile.tools.Values) {
        if((Get-FileHash -LiteralPath $tool.path).Hash -ne $tool.sha256){throw "Pinned executable changed: $($tool.path)"}
    }
    $id="$mode-roi-off-v1"
    $profile.adapter='colmap-3.12.6_openmvs-2.4.0-boost/3'
    $profile.profile_id=$id
    $profile.profile_version=1
    $profile.roi_policy='disabled'
    $profile.effective_roi_parameters=@{DensifyPointCloud=@{'estimate-roi'=0;'crop-to-roi'=0};ReconstructMesh=@{'crop-to-roi'=0;'integrate-only-roi'=0}}
    $profile.base_profile_sha256=$old.sha256
    $path=[IO.Path]::GetFullPath("$OutputDirectory/$id.json")
    $profile|ConvertTo-Json -Depth 12|Set-Content -LiteralPath $path -Encoding utf8NoBOM
    $hash=(Get-FileHash -LiteralPath $path).Hash.ToLowerInvariant()
    $config.profiles[$id]=@{path=$path;sha256=$hash;qualification_status='candidate'}
    $records+=@{id=$id;version=1;path=$path;sha256=$hash;base_profile=$old;qualification_status='candidate';engines_changed=$false}
}
$config|ConvertTo-Json -Depth 15|Set-Content -LiteralPath "$RuntimeDirectory/config.json" -Encoding utf8NoBOM
@{schema_version=1;profiles=$records;runtime_config=[IO.Path]::GetFullPath("$RuntimeDirectory/config.json");note='Candidate definitions are immutable. Qualification status/evidence and recommendation belong to the runtime registry, not these profile files.'}|ConvertTo-Json -Depth 10|Set-Content -LiteralPath "$OutputDirectory/receipt.json" -Encoding utf8NoBOM
Write-Output "$OutputDirectory/receipt.json"
Write-Output "$RuntimeDirectory/config.json"

