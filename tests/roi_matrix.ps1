#Requires -Version 7.2
param([string]$CaseDir,[string]$Profiles,[string]$Fixture,
      [string]$BuildDir,[string]$Blender='C:/Program Files (x86)/Steam/steamapps/common/Blender/blender.exe')
. "$PSScriptRoot/../scripts/toolchain.ps1"
foreach($value in $CaseDir,$Profiles,$Fixture,$BuildDir){if(-not $value){throw 'All matrix paths are required'}}
$casePath=[IO.Path]::GetFullPath($CaseDir)
if(Test-Path -LiteralPath $casePath){throw 'Matrix requires a new case directory'}
New-Item -ItemType Directory -Path $casePath | Out-Null
$matrix=[ordered]@{schema_version=1;state='running';fixture=$Fixture;case=$casePath;scope='Sequential functional qualification, not a controlled benchmark';peak_ram='not_measured';peak_vram='not_measured';runs=@()}
function Save-Matrix {$matrix|ConvertTo-Json -Depth 10|Set-Content -LiteralPath "$casePath/matrix.json" -Encoding utf8}
Save-Matrix
try {
    foreach($mode in 'CPU','CUDA'){
        $profile=Join-Path $Profiles ($mode.ToLowerInvariant()+'-roi-off-v1.json')
        $timer=[Diagnostics.Stopwatch]::StartNew()
        & "$PSScriptRoot/../scripts/e2e.ps1" -Mode $mode -CaseDir $casePath -Custom -Photos "$Fixture/images" -BuildDir $BuildDir -ProfilePath $profile
        $attempt=@(Get-ChildItem -LiteralPath $casePath -Directory|Where-Object {$_.Name.StartsWith($mode.ToLowerInvariant()+'-')})
        if($attempt.Count -ne 1){throw 'Expected exactly one fresh attempt per mode'}
        $report=Get-Content -Raw -LiteralPath "$($attempt[0].FullName)/report.json"|ConvertFrom-Json
        if($report.state -ne 'completed'){throw 'Reconstruction failed'}
        $accuracy=Join-Path $attempt[0].FullName 'accuracy.json'
        & $Blender --background --factory-startup --disable-autoexec --offline-mode --threads 4 --python-exit-code 1 --python "$PSScriptRoot/synthetic_accuracy.py" -- $Fixture $casePath "$($attempt[0].FullName)/master/master.obj" $accuracy *> "$($attempt[0].FullName)/accuracy.log"
        & $Blender --background --factory-startup --disable-autoexec --offline-mode --threads 4 --python-exit-code 1 --python "$PSScriptRoot/synthetic_diagnostic.py" -- $accuracy "$($attempt[0].FullName)/diagnostic" *> "$($attempt[0].FullName)/diagnostic.log"
        $timer.Stop()
        $matrix.runs+=@{mode=$mode;attempt=$attempt[0].FullName;profile=$profile;profile_sha256=(Get-FileHash $profile).Hash.ToLowerInvariant();accuracy=$accuracy;wall_seconds=$timer.Elapsed.TotalSeconds;bytes=(Get-ChildItem -LiteralPath $attempt[0].FullName -Recurse -File|Measure-Object Length -Sum).Sum}
        Save-Matrix
    }
    $matrix.state='passed'
} catch {
    $matrix.state='failed';$matrix.error=$_.Exception.Message
    throw
} finally {Save-Matrix;Write-Output "$casePath/matrix.json"}

