param([string]$OutputRoot='', [string]$SourceRoot='', [string]$Blender='C:/Program Files (x86)/Steam/steamapps/common/Blender/blender.exe')
$ErrorActionPreference='Stop'
$repo=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..'))
if(-not $OutputRoot){$OutputRoot=Join-Path $repo ('.local/processing-fixtures/3a-serial-mikk-'+[guid]::NewGuid())}
if(-not $SourceRoot){$SourceRoot=Join-Path $repo '.local/processing-fixtures/3a-route-canonical-v1'}
$OutputRoot=[IO.Path]::GetFullPath($OutputRoot)
if(Test-Path -LiteralPath $OutputRoot){throw 'Fresh output required'}
[IO.Directory]::CreateDirectory($OutputRoot)|Out-Null
function Run-Blender([string]$Name,[string]$Script,[string[]]$Arguments){
    & $Blender --background --factory-startup --offline-mode --disable-autoexec --threads 1 --python-exit-code 1 --python $Script -- @Arguments *> (Join-Path $OutputRoot ($Name+'.log'))
    if($LASTEXITCODE -ne 0){throw "Blender failed $Name; evidence retained"}
}
function Operation([string]$Name,[string]$Operation,[string]$Source,[hashtable]$Parameters){
    $request=@{operation=$Operation;source_directory=$Source;output_directory=(Join-Path $OutputRoot $Name);params=$Parameters;high_directory=(Join-Path $SourceRoot 'source');high_artifact_id='fixture-high';high_manifest_sha256='analytic-fixture-binding';native_task_threads=1;execution_policy=@{quad_tangent_policy='serial-native-mikk-v1'}}
    $path=Join-Path $OutputRoot ($Name+'.request.json');$request|ConvertTo-Json -Depth 20|Set-Content -LiteralPath $path
    Run-Blender $Name (Join-Path $repo 'src/processing/engine.py') @('--request',$path)
}
Operation 'bake' 'bake_textures' (Join-Path $SourceRoot 'uv') @{resolution=256;padding_px=4;maps=@('color','normal','ao');device_policy='cpu_only';allow_cpu_fallback=$false;ray_distance_ratio=.01;cage_extrusion_ratio=.005;ao_distance_ratio=.05;samples=16;seed=17}
Operation 'export' 'export_asset' (Join-Path $OutputRoot 'bake') @{format='all';scale=1;allow_unknown_scale=$true;roughness=.8;metallic=0}
Operation 'validation' 'validate_export' (Join-Path $OutputRoot 'export') @{}
Run-Blender 'stale-contracts' (Join-Path $PSScriptRoot '3a-contract-fixtures.py') @('--baked',(Join-Path $OutputRoot 'bake'),'--output',(Join-Path $OutputRoot 'stale-contracts'))
@{status='passed';scope='Fresh serial native-Mikk CPU bake, export, standalone validation and exact stale-attribute guards; reused immutable UV/source';output=$OutputRoot}|ConvertTo-Json|Set-Content -LiteralPath (Join-Path $OutputRoot 'report.json')
Write-Output (Join-Path $OutputRoot 'report.json')
