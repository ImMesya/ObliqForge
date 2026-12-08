#Requires -Version 7.2
param([Parameter(Mandatory)][string]$RuntimeConfig,[Parameter(Mandatory)][string]$SyntheticCase,
      [Parameter(Mandatory)][string]$BuddhaShared,[Parameter(Mandatory)][string]$BuddhaCpu,
      [Parameter(Mandatory)][string]$BuddhaCuda)
. "$PSScriptRoot/toolchain.ps1"
$configPath=(Resolve-Path -LiteralPath $RuntimeConfig).Path
$config=Get-Content -LiteralPath $configPath -Raw|ConvertFrom-Json -AsHashtable
if([IO.Path]::GetFullPath($config.runtime_dir) -ne [IO.Path]::GetFullPath("$local/runtime-1b1")){throw 'This qualification only updates the isolated 1B1 runtime'}
$output="$local/qualification-1b1/$([guid]::NewGuid())"
New-Item -ItemType Directory -Path $output | Out-Null
Copy-Item -LiteralPath $configPath -Destination "$output/config-before.json"
function Read-Report([string]$Path){Get-Content -LiteralPath $Path -Raw|ConvertFrom-Json -AsHashtable}
function Digest([string]$Path){(Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()}
$matrix=Read-Report "$SyntheticCase/matrix.json"
if($matrix.state -ne 'passed' -or $matrix.runs.Count -ne 2){throw 'Both fresh synthetic runs must pass'}
$shared=Read-Report "$BuddhaShared/report.json"
if($shared.state -ne 'completed' -or $shared.fixture -ne 'Buddha-v1.0' -or $shared.registered_images -lt 54){throw 'Buddha registration gate failed'}
$receipt=[ordered]@{schema_version=1;state='running';scope='This host, frozen synthetic oracle and Buddha v1; no general accuracy guarantee';peak_ram='not_measured';peak_vram='not_measured';evidence=@()}
try {
    foreach($mode in 'cpu','cuda'){
        $key="$mode-roi-off-v1";$spec=$config.profiles[$key]
        if((Digest $spec.path) -ne $spec.sha256){throw 'Profile hash changed'}
        $profile=Read-Report $spec.path
        if($profile.roi_policy -ne 'disabled' -or $profile.profile_id -ne $key -or $profile.profile_version -ne 1){throw 'Unexpected profile'}
        foreach($tool in $profile.tools.Values){if((Digest $tool.path) -ne $tool.sha256){throw 'Backend binary changed'}}
        $synthetic=@($matrix.runs|Where-Object {$_.mode.ToLowerInvariant() -eq $mode})
        if($synthetic.Count -ne 1){throw 'Missing unique synthetic mode'}
        $accuracy=Read-Report $synthetic[0].accuracy
        if($accuracy.state -ne 'passed' -or $accuracy.criteria_sha256 -ne 'a518fbb8fd8e39f1344a6d7c0bb2d19357323090d85451e6379be1493da57aaa' -or @($accuracy.gates.Values|Where-Object {$_ -ne $true}).Count){throw 'Frozen synthetic gate failed'}
        if((Digest $accuracy.master) -ne $accuracy.master_sha256){throw 'Synthetic master changed'}
        $buddha=if($mode -eq 'cpu'){$BuddhaCpu}else{$BuddhaCuda}
        foreach($attempt in $synthetic[0].attempt,$buddha){
            $report=Read-Report "$attempt/report.json"
            if($report.state -ne 'completed' -or $report.validation.status -ne 'passed' -or $report.profile_sha256 -ne $spec.sha256 -or $report.roi_policy -ne 'disabled'){throw 'Pipeline/profile/structural validation mismatch'}
            foreach($field in 'roi_scene_import','roi_scene_dense','roi_scene_texture_input'){
                if($report[$field].canonical_unbounded -ne $true -or $report[$field].exact_eof -ne $true){throw 'Inherited ROI was not excluded'}
            }
            $expected=if($mode -eq 'cpu'){'cpu'}else{'cuda:0'}
            if($report.device_evidence.effective_device -ne $expected -or $report.device_evidence.completed_maps -le 0){throw 'Actual depth-map device evidence missing'}
            if(@($report.stages|Where-Object {$_.ContainsKey('reused') -and $_.reused}).Count){throw 'Qualification requires fresh depth workspaces'}
            foreach($file in $report.artifact_sha256.Keys){if((Digest "$attempt/master/$file") -ne $report.artifact_sha256[$file]){throw 'Master changed'}}
            $receipt.evidence+=@{mode=$mode;report="$attempt/report.json";report_sha256=(Digest "$attempt/report.json");device=$report.device_evidence;profile_id=$key;profile_sha256=$spec.sha256;input_fingerprint=$report.input_fingerprint}
        }
        $receipt.evidence+=@{mode=$mode;accuracy=$synthetic[0].accuracy;sha256=(Digest $synthetic[0].accuracy);gates=$accuracy.gates;cameras=$accuracy.cameras;surface=$accuracy.surface}
    }
    $cpu=Read-Report "$BuddhaCpu/report.json";$cuda=Read-Report "$BuddhaCuda/report.json"
    if($cpu.input_fingerprint -ne $cuda.input_fingerprint -or $cpu.input_fingerprint -ne $shared.input_fingerprint){throw 'Buddha pair must use exactly the same verified undistortion'}
    $sCpu=Read-Report "$($matrix.runs[0].attempt)/report.json";$sCuda=Read-Report "$($matrix.runs[1].attempt)/report.json"
    if($sCpu.input_fingerprint -ne $sCuda.input_fingerprint){throw 'Synthetic pair must share undistortion'}
    $receipt.state='qualified'
    $receipt|ConvertTo-Json -Depth 20|Set-Content -LiteralPath "$output/report.json" -Encoding utf8
    foreach($key in 'cpu-roi-off-v1','cuda-roi-off-v1'){
        $config.profiles[$key].qualification_status='qualified'
        $config.profiles[$key].qualification_evidence=@{path="$output/report.json";sha256=(Digest "$output/report.json")}
    }
    $config.recommended_profiles=@('cuda-roi-off-v1','cpu-roi-off-v1')
    $temporary="$configPath.$([guid]::NewGuid()).tmp"
    $config|ConvertTo-Json -Depth 20|Set-Content -LiteralPath $temporary -Encoding utf8
    [IO.File]::Move($temporary,$configPath,$true)
    Copy-Item -LiteralPath $configPath -Destination "$output/config-after.json"
    Write-Output "$output/report.json"
} catch {
    $receipt.state='failed';$receipt.error=$_.Exception.Message
    $receipt|ConvertTo-Json -Depth 20|Set-Content -LiteralPath "$output/report.json" -Encoding utf8
    throw
}

