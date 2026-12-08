param([Parameter(Mandatory)][string]$ProfilePath,[Parameter(Mandatory)][string]$ReferenceRun)
$ErrorActionPreference='Stop'
$PSNativeCommandUseErrorActionPreference=$false
$profileData=Get-Content -Raw -LiteralPath $ProfilePath|ConvertFrom-Json
if(-not $profileData.cuda_capable){throw 'This check requires a CUDA-enabled build'}
$tool=$profileData.tools.DensifyPointCloud
if((Get-FileHash $tool.path).Hash -ne $tool.sha256){throw 'Unqualified executable'}
$ref=(Resolve-Path -LiteralPath $ReferenceRun).Path
$work=Join-Path (Split-Path $ref) ('cpu-override-'+[guid]::NewGuid())
New-Item -ItemType Directory -Path $work|Out-Null
Copy-Item -LiteralPath "$ref/scene.mvs" -Destination "$work/scene.mvs"
$arguments=@('scene.mvs','-o','dense.mvs','--cuda-device','-2','--resolution-level','4',
    '--max-resolution','320','--min-resolution','128','--number-views','3','--number-views-fuse','2',
    '--iters','1','--geometric-iters','0','--max-threads','2')
$report=[ordered]@{purpose='CUDA-build CPU override routing check, reduced resolution, excluded from benchmark';
    requested='cpu';build_has_cuda=$true;effective='unknown';started_utc=[datetime]::UtcNow.ToString('o');
    executable=$tool.path;sha256=$tool.sha256;args=$arguments;input_sha256=(Get-FileHash "$work/scene.mvs").Hash;
    state='running'}
function Save {
    $path=Join-Path $work 'override.json'
    $temp=Join-Path $work ('override-'+[guid]::NewGuid()+'.tmp')
    $bytes=[Text.UTF8Encoding]::new($false).GetBytes(($report|ConvertTo-Json -Depth 5))
    $stream=[IO.FileStream]::new($temp,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,
        [IO.FileShare]::None,4096,[IO.FileOptions]::WriteThrough)
    try { $stream.Write($bytes,0,$bytes.Length); $stream.Flush($true) } finally { $stream.Dispose() }
    if([IO.File]::Exists($path)){ [IO.File]::Replace($temp,$path,[NullString]::Value) }
    else { [IO.File]::Move($temp,$path) }
    $saved=[IO.File]::ReadAllText($path)|ConvertFrom-Json -ErrorAction Stop
    if($null -eq $saved -or $saved.state -ne $report.state){throw 'CPU override report verification failed'}
}
Save
$timer=[Diagnostics.Stopwatch]::StartNew()
Push-Location $work
try {
    & $tool.path @arguments *> console.log
    $report['exit_code']=$LASTEXITCODE
    if($LASTEXITCODE){throw "Backend failure $LASTEXITCODE"}
    $log=Get-ChildItem -LiteralPath $work -Filter 'DensifyPointCloud-*.log'|Select-Object -First 1
    $txt=Get-Content -Raw -LiteralPath $log.FullName
    $cpu=[regex]::Matches($txt,'OBLIQFORGE_DEPTHMAP device=cpu image=([0-9]+)')
    if($cpu.Count -eq 0 -or $txt.Contains('OBLIQFORGE_DEPTHMAP device=cuda')){throw 'CPU mode unconfirmed'}
    if((Get-Item "$work/dense.ply").Length -le 0){throw 'Empty dense result'}
    $report['effective']='cpu'
    $report['completed_maps']=$cpu.Count
    $report['log']=$log.Name
    $report['state']='completed'
} catch {
    $report['state']='failed'
    $report['error']=$_.Exception.Message
    throw
} finally {
    Pop-Location
    $report['finished_utc']=[datetime]::UtcNow.ToString('o')
    $report['duration_ms']=$timer.ElapsedMilliseconds
    Save
    Write-Output "$work/override.json"
}
