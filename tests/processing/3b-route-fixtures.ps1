param([string]$OutputRoot='', [string]$Blender='C:/Program Files (x86)/Steam/steamapps/common/Blender/blender.exe')
$ErrorActionPreference='Stop'
$repo=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..'))
if(-not $OutputRoot){$OutputRoot=Join-Path $repo ('.local/processing-fixtures/3b-route-'+[guid]::NewGuid())}
$OutputRoot=[IO.Path]::GetFullPath($OutputRoot)
if(Test-Path -LiteralPath $OutputRoot){throw 'Fresh output required'}
[IO.Directory]::CreateDirectory($OutputRoot)|Out-Null
if((Get-FileHash -LiteralPath $Blender -Algorithm SHA256).Hash.ToLowerInvariant() -ne 'e546b2a0d81ae19bd5b306b668733102d91d23db2e2be02d68b7ecbe548af0a1'){throw 'Pinned Blender SHA mismatch'}
$binding=@{}
Get-ChildItem -LiteralPath (Join-Path $repo 'src/processing') -File | Where-Object Extension -in @('.py','.json') | ForEach-Object {$binding[$_.Name]=(Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()}
$binding|ConvertTo-Json|Set-Content -LiteralPath (Join-Path $OutputRoot 'processing-sha256.json')
function Run-Blender([string]$Name,[string]$Script,[string[]]$Arguments){
    foreach($key in $binding.Keys){if((Get-FileHash -LiteralPath (Join-Path $repo ('src/processing/'+$key)) -Algorithm SHA256).Hash.ToLowerInvariant() -ne $binding[$key]){throw 'Processing scripts changed during fixture'}}
    $arguments=@('--background','--factory-startup','--offline-mode','--disable-autoexec','--debug-cycles','--threads','1','--python-exit-code','1','--python',$Script,'--')+$Arguments
    $quoted=$arguments|ForEach-Object {'"'+$_.Replace('"','\"')+'"'}
    $process=Start-Process -FilePath $Blender -ArgumentList $quoted -WindowStyle Hidden -RedirectStandardOutput (Join-Path $OutputRoot ($Name+'.log')) -RedirectStandardError (Join-Path $OutputRoot ($Name+'.stderr.log')) -PassThru
    Write-Output ("Started "+$Name+" owned PID "+$process.Id);$process.WaitForExit()
    if($process.ExitCode -ne 0){throw "Blender failed $Name; evidence retained"}
    Write-Output ("Completed "+$Name)
}
Run-Blender 'source' (Join-Path $PSScriptRoot '3b-fixture.py') @('--output',(Join-Path $OutputRoot 'source'))
function Operation([string]$Name,[string]$Operation,[string]$Source,[hashtable]$Parameters){
    $request=@{operation=$Operation;source_directory=(Join-Path $OutputRoot $Source);output_directory=(Join-Path $OutputRoot $Name);params=$Parameters;
        source_artifact_id='fixture-lod0';source_manifest_sha256='analytic-lod0-fixture-binding';
        high_directory=(Join-Path $OutputRoot 'source/prepared');high_artifact_id='fixture-high';high_manifest_sha256='analytic-fixture-binding';
        native_task_threads=1;execution_policy=@{quad_tangent_policy='serial-native-mikk-v1'}}
    $path=Join-Path $OutputRoot ($Name+'.request.json');$request|ConvertTo-Json -Depth 20|Set-Content -LiteralPath $path
    Run-Blender $Name (Join-Path $repo 'src/processing/engine.py') @('--request',$path)
}
$uv=@{resolution=256;padding_px=4;uv_profile='smart89-concave-v2';shading_policy='preserve'}
$cpu=@{resolution=256;padding_px=4;maps=@('color','normal','ao');device_policy='cpu_only';allow_cpu_fallback=$false;
    ray_distance_ratio=.01;cage_extrusion_ratio=.005;ao_distance_ratio=.05;samples=16;seed=17}
Operation 'lod0-uv' 'unwrap_uv' 'source/quad' $uv
Operation 'lod0-bake' 'bake_textures' 'lod0-uv' $cpu
Operation 'lod0-export' 'export_asset' 'lod0-bake' @{format='all';scale=1;allow_unknown_scale=$true;roughness=.8;metallic=0}
Operation 'lod0-validation' 'validate_export' 'lod0-export' @{}
Operation 'lod1-geometry' 'lod_optimize' 'lod0-export' @{triangle_budget=600;shading_policy='smooth';hard_boundary_policy='preserve_marked'}
Operation 'lod1-uv' 'unwrap_uv' 'lod1-geometry' $uv
Operation 'lod1-cpu' 'bake_textures' 'lod1-uv' $cpu
$gpu=$cpu.Clone();$gpu.device_policy='gpu_required'
Operation 'lod1-cuda' 'bake_textures' 'lod1-uv' $gpu
Operation 'lod1-export' 'export_asset' 'lod1-cuda' @{format='both';scale=1;allow_unknown_scale=$true;roughness=.8;metallic=0}
Operation 'lod1-validation' 'validate_export' 'lod1-export' @{}
Run-Blender 'binding-and-device-checks' (Join-Path $PSScriptRoot '3b-binding-fixtures.py') @('--root',$OutputRoot)
@{status='passed';scope='Actual small analytic two-atlas open/marked-crease LOD0 to independent LOD1; CPU/CUDA and separate import';output=$OutputRoot}|ConvertTo-Json|Set-Content -LiteralPath (Join-Path $OutputRoot 'report.json')
Write-Output (Join-Path $OutputRoot 'report.json')
