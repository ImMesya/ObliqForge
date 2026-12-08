param([Parameter(Mandatory)][string]$Exe,[Parameter(Mandatory)][string]$Runs)
$ErrorActionPreference='Stop'
$PSNativeCommandUseErrorActionPreference=$false
$root = Join-Path $Runs ([guid]::NewGuid())
$images=Join-Path $root 'images'
New-Item -ItemType Directory -Path $images -Force |Out-Null
$profilePath=Join-Path $root 'profile.json'
@{adapter='colmap-3.12.6_openmvs-2.4.0-boost/2';cuda_capable=$false;tools=@{}}|ConvertTo-Json |Set-Content $profilePath
function MustFail([string]$label,[string]$fixture,[string]$errorText) {
    $output=Join-Path $root $label
    & $Exe prepare $profilePath $images $output $fixture
    if($LASTEXITCODE -eq 0){throw "$label unexpectedly succeeded"}
    $report=Get-Content -Raw -LiteralPath "$output/report.json" |ConvertFrom-Json
    if($report.state -ne 'failed' -or $report.error -notmatch $errorText){throw "$label lost error report"}
    if(Test-Path "$output/master"){throw 'Invalid output was published'}
}
MustFail 'insufficient' 'custom' 'three input'
foreach($n in 1..3){[IO.File]::WriteAllText("$images/$n.png","invalid$n")}
MustFail 'wrong-fixture' 'buddha' 'identity mismatch'
MustFail 'untrusted-backend' 'custom' 'Unqualified tool'
$r=Get-Content -Raw "$root/untrusted-backend/report.json"|ConvertFrom-Json
if ($r.stages.Count -ne 1 -or $r.stages[0].state -ne 'failed' -or $null -ne $r.stages[0].exit_code){throw 'Stage status incorrect'}
Write-Output "Failure reports: $root"
