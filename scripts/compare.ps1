param([Parameter(Mandatory)][string]$CpuRun,[Parameter(Mandatory)][string]$CudaRun)
. "$PSScriptRoot/toolchain.ps1"
$cpu=Get-Content -Raw -LiteralPath (Join-Path $CpuRun 'report.json') |ConvertFrom-Json
$gpu=Get-Content -Raw -LiteralPath (Join-Path $CudaRun 'report.json') |ConvertFrom-Json
if($cpu.state -ne 'completed' -or $gpu.state -ne 'completed'){throw 'Two successful reconstructions are required'}
if($cpu.effective_device -ne 'cpu' -or $gpu.effective_device -ne 'cuda:0'){throw 'Unconfirmed device'}
if($cpu.input_fingerprint -ne $gpu.input_fingerprint -or $cpu.scene_sha256 -ne $gpu.scene_sha256){throw 'Different inputs'}
if(($cpu.dense_parameters|ConvertTo-Json -Compress) -ne ($gpu.dense_parameters|ConvertTo-Json -Compress)){throw 'Different settings'}
function Stats($run) {
    $stage=@($run.stages|Where-Object stage -eq 'densify')
    if($stage.Count -ne 1){throw 'Missing dense timing'}
    [ordered]@{device=$run.effective_device;build_has_cuda=$run.cuda_capable_build;dense_seconds=$stage[0].elapsed_ms/1000;
        stage_seconds=@($run.stages|ForEach-Object {[ordered]@{stage=$_.stage;seconds=$_.elapsed_ms/1000}});
        evidence=$run.device_evidence;model=$run.master}
}
$result=[ordered]@{input_sha256=$gpu.input_fingerprint;scene_sha256=$gpu.scene_sha256;parameters=$gpu.dense_parameters;
    cpu=(Stats $cpu);cuda=(Stats $gpu);cpu_run=(Resolve-Path $CpuRun).Path;cuda_run=(Resolve-Path $CudaRun).Path}
$result['dense_time_ratio']=$result['cpu'].dense_seconds / $result['cuda'].dense_seconds
$result|ConvertTo-Json -Depth 7
