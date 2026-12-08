#Requires -Version 7.2
param([switch]$RefreshProcessing)
. "$PSScriptRoot/toolchain.ps1"
$runtime="$local/runtime-3A";$path="$runtime/config.json"
if((Test-Path $path)-and -not $RefreshProcessing){throw 'Existing runtime preserved; use explicit -RefreshProcessing after ensuring worker idle'}
$config=Get-Content "$local/runtime-1b1/config.json" -Raw|ConvertFrom-Json -AsHashtable
$config.runtime_dir=$runtime
$config.processing_remesh_timeout_ms=1800000
$config.minimum_free_bytes=21474836480
$config.source_attribution_by_manifest_sha256=@{
    'a32a8a0cbcc0478457a0365b0cd3a6bcc75b01b3a0818f54db85ccaca76e393a'=@{
        dataset='Buddha v1';authors=@('Simone Gasparini','Fabien Castan','Yann Lanthony')
        license='CC BY 4.0';source='https://doi.org/10.5281/zenodo.1203283'
        license_url='https://creativecommons.org/licenses/by/4.0/'
        changes='Photogrammetric reconstruction, explicit cleanup, QuadriFlow remesh, UV and texture baking'
        evidence='Preserved project README dataset attribution; applies only to this exact prepared manifest SHA'
    }
}
$config.staging_root="$local/staging-3A"
$config.write_roots=@("$local/projects-3A","$local/projects-2","$local/projects-1b1")
$config.read_roots+=@("$local/fixtures-3A")
foreach($dir in @($runtime,$config.staging_root)+$config.write_roots+@("$local/fixtures-3A")){[void][IO.Directory]::CreateDirectory($dir)}
$profile=Get-Content $config.profiles['cpu-roi-off-v1'].path -Raw|ConvertFrom-Json -AsHashtable
$blender=$profile.tools.blender
if((Get-FileHash -LiteralPath $blender.path).Hash -ne $blender.sha256){throw 'Pinned Blender changed'}
$package="$local/processing-packages/$([guid]::NewGuid())"
New-Item -ItemType Directory -Path $package|Out-Null
$hashes=[ordered]@{}
Get-ChildItem "$repo/src/processing" -File|Where-Object {$_.Extension -in '.py','.json'}|Sort-Object Name|ForEach-Object{
    Copy-Item -LiteralPath $_.FullName -Destination "$package/$($_.Name)"
    $hashes[$_.Name]=(Get-FileHash -LiteralPath "$package/$($_.Name)").Hash.ToLowerInvariant()
}
if(-not $hashes.Contains('engine.py') -or -not $hashes.Contains('criteria.json')){throw 'Processing engine and frozen criteria are required'}
$config.processing=@{adapter='blender-assets/1';blender=$blender;scripts_root=$package;script_sha256=$hashes;quad_tangent_policy='serial-native-mikk-v1'}
if(Test-Path $path){Copy-Item $path "$package/runtime-config-before.json"}
$config|ConvertTo-Json -Depth 24|Set-Content $path -Encoding utf8NoBOM
@{state='prepared';package=$package;config=$path;blender=$blender;script_sha256=$hashes;created_utc=[datetime]::UtcNow.ToString('o')}|ConvertTo-Json -Depth 12|Set-Content "$package/package-receipt.json" -Encoding utf8NoBOM
Write-Output "$package/package-receipt.json"
Write-Output $path


