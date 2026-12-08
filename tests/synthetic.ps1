param([string]$Blender='C:/Program Files (x86)/Steam/steamapps/common/Blender/blender.exe',
      [string]$Fixture,[string]$Case,[switch]$GenerateOnly)
$ErrorActionPreference='Stop'
$PSNativeCommandUseErrorActionPreference=$true
$root=Split-Path $PSScriptRoot
if(-not $Fixture){$Fixture=Join-Path $root ('.local/fixtures-1b/synthetic_'+[guid]::NewGuid())}
$Fixture=[IO.Path]::GetFullPath($Fixture)
if(-not (Test-Path -LiteralPath $Fixture)) {
    $parent=Split-Path $Fixture
    New-Item -ItemType Directory -Force -Path $parent | Out-Null
    & $Blender --background --factory-startup --disable-autoexec --offline-mode --threads 4 --python-exit-code 1 --python "$PSScriptRoot/synthetic_fixture.py" -- $Fixture
}
if($GenerateOnly){Write-Output $Fixture;exit 0}
$manifest=Get-Content -Raw -LiteralPath "$Fixture/fixture.json" | ConvertFrom-Json
if($manifest.state -ne 'complete'){throw 'Fixture did not complete'}
if(-not $Case){$Case=Join-Path $root ('.local/cases/synthetic-1b-'+[guid]::NewGuid())}
$Case=[IO.Path]::GetFullPath($Case)
if(Test-Path -LiteralPath $Case){throw 'Use a new case directory; preserve every prior run'}
& pwsh -NoProfile -File "$root/scripts/e2e.ps1" -Mode CUDA -BuildDir "$root/out/build-1b" -Custom -Photos "$Fixture/images" -CaseDir $Case
$attempt=Get-ChildItem -LiteralPath $Case -Directory -Filter 'cuda-*' | Select-Object -First 1
if(-not $attempt){throw 'No completed dense attempt'}
$report=Join-Path $Fixture ('accuracy-'+[guid]::NewGuid()+'.json')
& $Blender --background --factory-startup --disable-autoexec --offline-mode --threads 4 --python-exit-code 1 --python "$PSScriptRoot/synthetic_accuracy.py" -- $Fixture $Case "$($attempt.FullName)/master/master.obj" $report
Write-Output $report
