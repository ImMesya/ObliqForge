param([string]$OutputRoot='', [string]$Blender='C:/Program Files (x86)/Steam/steamapps/common/Blender/blender.exe')
$ErrorActionPreference='Stop'
$repo=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..'))
if(-not $OutputRoot){$OutputRoot=Join-Path $repo ('.local/processing-fixtures/3a-route-'+[guid]::NewGuid())}
$OutputRoot=[IO.Path]::GetFullPath($OutputRoot)
if(Test-Path -LiteralPath $OutputRoot){throw 'Fresh output required'}
[IO.Directory]::CreateDirectory($OutputRoot)|Out-Null
function Run-Blender([string]$Name,[string]$Script,[string[]]$Arguments,[int]$NativeTaskThreads=6){
    & $Blender --background --factory-startup --offline-mode --disable-autoexec --threads $NativeTaskThreads --python-exit-code 1 --python $Script -- @Arguments *> (Join-Path $OutputRoot ($Name+'.log'))
    if($LASTEXITCODE -ne 0){throw "Blender failed $Name; evidence retained"}
}
Run-Blender 'source' (Join-Path $PSScriptRoot '3a-fixture.py') @('--output',(Join-Path $OutputRoot 'source'))
function Operation([string]$Name,[string]$Operation,[string]$Source,[hashtable]$Parameters){
    $request=@{operation=$Operation;source_directory=(Join-Path $OutputRoot $Source);output_directory=(Join-Path $OutputRoot $Name);params=$Parameters;high_directory=(Join-Path $OutputRoot 'source');high_artifact_id='fixture-high';high_manifest_sha256='analytic-fixture-binding'}
    $nativeTaskThreads=6
    if($Operation -in @('bake_textures','export_asset','validate_export')){
        $nativeTaskThreads=1
        $request.native_task_threads=1
        $request.execution_policy=@{quad_tangent_policy='serial-native-mikk-v1'}
    }
    $path=Join-Path $OutputRoot ($Name+'.request.json');$request|ConvertTo-Json -Depth 20|Set-Content -LiteralPath $path
    Run-Blender $Name (Join-Path $repo 'src/processing/engine.py') @('--request',$path) $nativeTaskThreads
}
Operation 'remesh' 'remesh_quad' 'source' @{target_faces=500;seed=17;preserve_boundary=$true;preserve_sharp=$false;symmetry=$false;shading_policy='smooth'}
Operation 'uv' 'unwrap_uv' 'remesh' @{resolution=256;padding_px=4;uv_profile='smart66-concave-v2';shading_policy='preserve'}
Operation 'bake' 'bake_textures' 'uv' @{resolution=256;padding_px=4;maps=@('color','normal','ao');device_policy='cpu_only';allow_cpu_fallback=$false;ray_distance_ratio=.01;cage_extrusion_ratio=.005;ao_distance_ratio=.05;samples=16;seed=17}
Operation 'export' 'export_asset' 'bake' @{format='all';scale=1;allow_unknown_scale=$true;roughness=.8;metallic=0}
Operation 'validation' 'validate_export' 'export' @{}
@{status='passed';scope='actual separate managed Blender CPU fixture stages';output=$OutputRoot}|ConvertTo-Json|Set-Content -LiteralPath (Join-Path $OutputRoot 'report.json')
Write-Output (Join-Path $OutputRoot 'report.json')
