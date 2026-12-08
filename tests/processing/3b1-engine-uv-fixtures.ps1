param([string]$OutputRoot='', [string]$Blender='C:/Program Files (x86)/Steam/steamapps/common/Blender/blender.exe')
$ErrorActionPreference='Stop'
$repo=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..'))
if(-not $OutputRoot){$OutputRoot=Join-Path $repo ('.local/tests-3B1/engine-uv-'+[guid]::NewGuid())}
$OutputRoot=[IO.Path]::GetFullPath($OutputRoot)
if(Test-Path -LiteralPath $OutputRoot){throw 'New output required'}
[IO.Directory]::CreateDirectory($OutputRoot)|Out-Null
if((Get-FileHash -LiteralPath $Blender -Algorithm SHA256).Hash.ToLowerInvariant() -ne 'e546b2a0d81ae19bd5b306b668733102d91d23db2e2be02d68b7ecbe548af0a1'){throw 'Pinned Blender mismatch'}
$source=Join-Path $repo '.local/processing-fixtures/3b-route-3c450c7d-e10e-42c6-8529-e05fe035226d/lod1-geometry'
$high=Join-Path $repo '.local/processing-fixtures/3b-route-3c450c7d-e10e-42c6-8529-e05fe035226d/source/prepared'
$binding=@{}
Get-ChildItem -LiteralPath (Join-Path $repo 'src/processing') -File|Where-Object Extension -in @('.py','.json')|ForEach-Object {$binding[$_.Name]=(Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()}
$binding|ConvertTo-Json|Set-Content -LiteralPath (Join-Path $OutputRoot 'processing-sha256.json')
function Invoke-Owned([string]$Label,[string]$Script,[string[]]$Extra,[int]$Threads=6,[int]$ExpectedExit=0){
    foreach($name in $binding.Keys){if((Get-FileHash -LiteralPath (Join-Path $repo ('src/processing/'+$name)) -Algorithm SHA256).Hash.ToLowerInvariant() -ne $binding[$name]){throw 'Processing scripts changed'}}
    $arguments=@('--background','--factory-startup','--offline-mode','--disable-autoexec','--threads',"$Threads",'--python-exit-code','1','--python',$Script,'--')+$Extra
    $quoted=$arguments|ForEach-Object {'"'+$_.Replace('"','\"')+'"'}
    $owned=Start-Process -FilePath $Blender -ArgumentList $quoted -WindowStyle Hidden -RedirectStandardOutput (Join-Path $OutputRoot ($Label+'.log')) -RedirectStandardError (Join-Path $OutputRoot ($Label+'.stderr.log')) -PassThru
    Write-Output ("Owned "+$Label+" PID "+$owned.Id);$owned.WaitForExit()
    if($owned.ExitCode -ne $ExpectedExit){throw "Unexpected exit for $Label : $($owned.ExitCode)"}
}
foreach($guard in @(1,2)){
    $name='guard'+$guard
    $request=@{operation='unwrap_uv';source_directory=$source;output_directory=(Join-Path $OutputRoot $name);
        source_artifact_id='fixture-geometry';source_manifest_sha256='analytic-fixture';native_task_threads=6;
        params=@{resolution=256;padding_px=10;required_padding_px=10;bake_dilation_px=10;packing_guard_px=$guard;uv_profile='smart66-clearance-v1';shading_policy='preserve'}}
    $path=Join-Path $OutputRoot ($name+'.request.json');$request|ConvertTo-Json -Depth 20|Set-Content -LiteralPath $path
    Invoke-Owned $name (Join-Path $repo 'src/processing/engine.py') @('--request',$path)
}
$one=Get-Content -LiteralPath (Join-Path $OutputRoot 'guard1/result.json') -Raw|ConvertFrom-Json
$two=Get-Content -LiteralPath (Join-Path $OutputRoot 'guard2/result.json') -Raw|ConvertFrom-Json
if($one.state -ne 'completed' -or $two.state -ne 'completed' -or $one.uv_sha256 -eq $two.uv_sha256){throw 'Guard must produce a newly verified UV identity'}
foreach($key in @('positions','triangulation','corner_normals','material_assignment')){if($one.uv.attributes_after.$key -ne $two.uv.attributes_after.$key){throw 'Guard changed geometry/shading'}}
$request=@{operation='bake_textures';source_directory=(Join-Path $OutputRoot 'guard1');output_directory=(Join-Path $OutputRoot 'wrong-dilation');
    high_directory=$high;high_artifact_id='fixture-high';high_manifest_sha256='analytic-fixture-binding';native_task_threads=1;execution_policy=@{quad_tangent_policy='serial-native-mikk-v1'};
    params=@{resolution=256;padding_px=9;device_policy='gpu_required';allow_cpu_fallback=$false}}
$path=Join-Path $OutputRoot 'wrong-dilation.request.json';$request|ConvertTo-Json -Depth 20|Set-Content -LiteralPath $path
Invoke-Owned 'wrong-dilation' (Join-Path $repo 'src/processing/engine.py') @('--request',$path) 1 1
$negative=Get-Content -LiteralPath (Join-Path $OutputRoot 'wrong-dilation/result.json') -Raw|ConvertFrom-Json
if($negative.error_code -ne 'UV_BAKE_DILATION_BINDING_MISMATCH'){throw 'Unexpected dilation error'}
Invoke-Owned 'binding' (Join-Path $PSScriptRoot '3b1-uv-binding-fixtures.py') @('--directory',(Join-Path $OutputRoot 'guard1'),'--output',(Join-Path $OutputRoot 'binding-report.json')) 1
@{state='passed';scope='Actual engine UV with6 native threads, reload, guard identity, wrong-dilation rejection before bake; policy binding with serial native tangents; no bake executed';
    output=$OutputRoot;uv_guard1=$one.uv_sha256;uv_guard2=$two.uv_sha256;negative=$negative.error_code}|ConvertTo-Json -Depth 10|Set-Content -LiteralPath (Join-Path $OutputRoot 'report.json')
Write-Output (Join-Path $OutputRoot 'report.json')
