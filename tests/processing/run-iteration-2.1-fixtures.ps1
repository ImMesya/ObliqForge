param([string]$Blender='C:/Program Files (x86)/Steam/steamapps/common/Blender/blender.exe',[string]$OutputRoot='')
$ErrorActionPreference='Stop'
$repo=[IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..'))
if(-not $OutputRoot){$OutputRoot=Join-Path $repo ('.local/processing-fixtures/iteration-2.1-suite-'+[guid]::NewGuid().ToString())}
$OutputRoot=[IO.Path]::GetFullPath($OutputRoot)
if(Test-Path -LiteralPath $OutputRoot){throw 'A fresh output directory is required'}
[IO.Directory]::CreateDirectory($OutputRoot)|Out-Null
$core=Join-Path $OutputRoot 'core'
& (Join-Path $PSScriptRoot 'run-adapter-fixtures.ps1') -Blender $Blender -OutputRoot $core
function Invoke-Fixture([string]$Name,[string]$Script,[string[]]$Arguments){
    & $Blender --background --factory-startup --offline-mode --threads 6 --debug-cycles --python-exit-code 1 --python (Join-Path $PSScriptRoot $Script) -- @Arguments *> (Join-Path $OutputRoot ($Name+'.log'))
    if($LASTEXITCODE -ne 0){throw "Fixture failed: $Name; original log and all output retained"}
}
Invoke-Fixture 'representations' 'representation-fixtures.py' @('--output',(Join-Path $OutputRoot 'representations'),'--baked',(Join-Path $core 'control-bake-gpu-v2'))
foreach($mode in @('rotated','mirrored')){
    Invoke-Fixture ('normal-'+$mode) 'normal-direction-fixture.py' @('--source',(Join-Path $core 'control-v1-20261106'),'--output',(Join-Path $OutputRoot ('normal-'+$mode)),'--uv-variant',$mode)
}
@{status='passed';core_report=(Join-Path $core 'suite-result.json');representation_report=(Join-Path $OutputRoot 'representations/report.json');rotated_report=(Join-Path $OutputRoot 'normal-rotated/normal-direction-result.json');mirrored_report=(Join-Path $OutputRoot 'normal-mirrored/normal-direction-result.json');criteria_sha256=(Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $repo 'src/processing/criteria.json')).Hash}|ConvertTo-Json -Depth 10|Set-Content -LiteralPath (Join-Path $OutputRoot 'report.json')
Write-Output (Join-Path $OutputRoot 'report.json')
