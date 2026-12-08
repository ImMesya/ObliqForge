param([string]$Blender='C:/Program Files (x86)/Steam/steamapps/common/Blender/blender.exe',[string]$OutputRoot='')
$ErrorActionPreference='Stop'
$repo=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..'))
if(-not $OutputRoot){$OutputRoot=Join-Path $repo ('.local/processing-fixtures/suite-'+[guid]::NewGuid().ToString())}
$OutputRoot=[IO.Path]::GetFullPath($OutputRoot)
if(Test-Path -LiteralPath $OutputRoot){throw 'Every fixture suite needs a new directory'}
[IO.Directory]::CreateDirectory($OutputRoot)|Out-Null
function Run-Blender([string]$Name,[string]$Script,[string[]]$ScriptArguments){
    & $Blender --background --factory-startup --offline-mode --threads 6 --debug-cycles --python-exit-code 1 --python $Script -- @ScriptArguments *> (Join-Path $OutputRoot ($Name+'.log'))
    if($LASTEXITCODE -ne 0){throw "Blender failed: $Name; see preserved log"}
}
function Run-Operation([string]$Name,[string]$Operation,[string]$Source,[hashtable]$Parameters,[string]$High='',[string]$Reuse=''){
    $request=@{operation=$Operation;source_directory=(Join-Path $OutputRoot $Source);output_directory=(Join-Path $OutputRoot $Name);params=$Parameters}
    if($High){$request.high_directory=Join-Path $OutputRoot $High}
    if($Reuse){$request.reuse_directory=Join-Path $OutputRoot $Reuse}
    $path=Join-Path $OutputRoot ($Name+'.request.json');$request|ConvertTo-Json -Depth 30|Set-Content -LiteralPath $path
    Run-Blender $Name (Join-Path $repo 'src/processing/engine.py') @('--request',$path)
    $result=Get-Content -Raw -LiteralPath (Join-Path $request.output_directory 'result.json')|ConvertFrom-Json
    if($result.state -ne 'completed'){throw "$Name not completed"}
    return $result
}
Run-Blender 'fixture' (Join-Path $repo 'tests/processing/fixture.py') @('--output',(Join-Path $OutputRoot 'control-v1-20261106'))
$null=Run-Operation 'control-optimize-v1' 'optimize_mesh' 'control-v1-20261106' @{triangle_budget=2000}
$null=Run-Operation 'control-uv-v1' 'unwrap_uv' 'control-optimize-v1' @{resolution=256;padding_px=4}
$bake=@{resolution=256;padding_px=4;maps=@('color','normal','ao');device_policy='cpu_only';allow_cpu_fallback=$false;ray_distance_ratio=.01;cage_extrusion_ratio=.005;ao_distance_ratio=.1;samples=16;seed=17}
$null=Run-Operation 'control-bake-cpu-v3' 'bake_textures' 'control-uv-v1' $bake 'control-v1-20261106'
$bake.device_policy='gpu_required'
$null=Run-Operation 'control-bake-gpu-v2' 'bake_textures' 'control-uv-v1' $bake 'control-v1-20261106'
$null=Run-Operation 'control-export-v2' 'export_asset' 'control-bake-gpu-v2' @{format='both';scale=1;allow_unknown_scale=$true;roughness=.8;metallic=0}
$null=Run-Operation 'control-validation-v1' 'validate_export' 'control-export-v2' @{}
Run-Blender 'assertions' (Join-Path $repo 'tests/processing/assertions.py') @('--base',$OutputRoot,'--output',(Join-Path $OutputRoot 'assertions'))
Run-Blender 'normal-direction' (Join-Path $repo 'tests/processing/normal-direction-fixture.py') @('--source',(Join-Path $OutputRoot 'control-v1-20261106'),'--output',(Join-Path $OutputRoot 'normal-direction'))
$bake.device_policy='cpu_only';$bake.maps=@('ao');$bake.ao_distance_ratio=.2
$cached=Run-Operation 'cache-ao-only' 'bake_textures' 'control-uv-v1' $bake 'control-v1-20261106' 'control-bake-cpu-v3'
if(($cached.bake.reused_maps -join ',') -ne 'mask,color,normal'){throw 'AO-only did not reuse only verified unaffected maps'}
$bad=Join-Path $OutputRoot 'corrupted-copy';Copy-Item -LiteralPath (Join-Path $OutputRoot 'control-bake-cpu-v3') -Destination $bad -Recurse
[IO.File]::AppendAllText((Join-Path $bad 'color.png'),'intentional checksum failure')
$bake.maps=@('color','normal','ao');$bake.ao_distance_ratio=.1
$recovered=Run-Operation 'cache-corruption-recovered' 'bake_textures' 'control-uv-v1' $bake 'control-v1-20261106' 'corrupted-copy'
if($recovered.bake.reused_maps -contains 'color' -or -not ($recovered.bake.cache_rejections|Where-Object {$_.map -eq 'color'})){throw 'Corrupted cached map was not rejected and recomputed'}
@{status='passed';output_directory=$OutputRoot;cpu_gpu='actual completed native Cycles bake';cache_ao_only=$cached.bake.reused_maps;corruption_rejections=$recovered.bake.cache_rejections;criteria_sha256=(Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $repo 'src/processing/criteria.json')).Hash}|ConvertTo-Json -Depth 20|Set-Content -LiteralPath (Join-Path $OutputRoot 'suite-result.json')
Write-Output (Join-Path $OutputRoot 'suite-result.json')
