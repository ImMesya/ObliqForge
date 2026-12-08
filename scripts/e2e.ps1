param([ValidateSet('CPU','CUDA','Prepare')][string]$Mode='CPU',[string]$CaseDir,
      [ValidateSet('cpu','cuda')][string]$BuildVariant,[string]$Photos,[switch]$Custom,[string]$BuildDir,[string]$ProfilePath)
. "$PSScriptRoot/toolchain.ps1"
if (-not $CaseDir) { $CaseDir = if ($env:OBLIQ_CASE) { $env:OBLIQ_CASE } else { "$local/cases/buddha-v1" } }
if (-not $Photos) { $Photos="$local/fixture/images" }
if (-not $BuildVariant) { $BuildVariant=if ($Mode -eq 'CUDA') { 'cuda' } else { 'cpu' } }
if(-not $ProfilePath){$ProfilePath="$local/profiles/$BuildVariant.json"}
if (-not $BuildDir) { $BuildDir="$repo/out/build" }
$exe=Join-Path $BuildDir 'obliqforge-reconstruct.exe'
foreach ($path in $profilePath,$exe,$Photos) {
    if (-not (Test-Path -LiteralPath $path)) { Write-Host "SKIPPED: missing $path"; exit 77 }
}
$CaseDir=[IO.Path]::GetFullPath($CaseDir)
$sourcePath=(Resolve-Path -LiteralPath $Photos).Path
$relative=[IO.Path]::GetRelativePath($sourcePath,$CaseDir)
if($relative -eq '.' -or (-not [IO.Path]::IsPathRooted($relative) -and $relative -ne '..' -and -not $relative.StartsWith('..\'))){
    throw 'CaseDir must be outside the photographs directory'
}
New-Item -ItemType Directory -Path $CaseDir -Force |Out-Null
$shared=Join-Path $CaseDir 'shared'
if (-not (Test-Path -LiteralPath $shared)) {
    $fixture=if($Custom){'custom'}else{'buddha'}
    & $exe prepare $profilePath $Photos $shared $fixture
} else {
    $prior=Get-Content -Raw -LiteralPath "$shared/report.json" |ConvertFrom-Json
    if($prior.state -ne 'completed'){throw "Shared preparation incomplete; inspect $shared/report.json and use a fresh -CaseDir"}
    if(-not $Custom -and ($prior.fixture -ne 'Buddha-v1.0' -or $prior.registered_images -lt 54)){throw 'Shared input did not pass the Buddha fixture gate'}
    $saved=Get-Content -Raw -LiteralPath "$shared/photos.json" |ConvertFrom-Json -AsHashtable
    $photosNow=@(Get-ChildItem -LiteralPath $Photos -File |Where-Object {$_.Extension -in '.png','.jpeg','.jpg'})
    if($photosNow.Count -ne $saved.Count){throw 'Shared photo count changed'}
    foreach($p in $photosNow){if ((Get-FileHash $p.FullName).Hash -ne $saved[$p.Name]){throw "Shared photo changed: $($p.Name)"}}
}
if ($Mode -ne 'Prepare') {
    $subdir = $Mode.ToLowerInvariant() + '-' + [guid]::NewGuid()
    & $exe dense $profilePath $shared (Join-Path $CaseDir $subdir) $Mode.ToLowerInvariant()
}
