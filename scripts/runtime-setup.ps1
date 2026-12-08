#Requires -Version 7.2
param([string]$RuntimeDir,[string]$ProjectsRoot,[string[]]$ReadRoots,[string]$StagingRoot)
. "$PSScriptRoot/toolchain.ps1"
if(-not $RuntimeDir){$RuntimeDir="$local/runtime-1b"}
if(-not $ProjectsRoot){$ProjectsRoot="$local/projects-1b"}
if(-not $ReadRoots){$ReadRoots=@("$local/fixture/images")}
if(-not $StagingRoot){$StagingRoot="$local/staging-1b"}
foreach($directory in @($RuntimeDir,$ProjectsRoot,$StagingRoot)){
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetFullPath($directory))
}
$profiles=[ordered]@{}
$evidence=[ordered]@{}
$historical=@{cpu='cpu-2a7c358d-457d-46d5-aa09-e9dece11518b';cuda='cuda-3ed8f0a3-12a9-48fd-9274-94be61b4cc3c'}
foreach($variant in 'cpu','cuda'){
    $current=Get-Content -Raw -LiteralPath "$local/profiles/$variant.json"|ConvertFrom-Json
    $path=Join-Path $current.probe_dir 'profile.json'
    if((Get-FileHash -LiteralPath $path).Hash -ne (Get-FileHash -LiteralPath "$local/profiles/$variant.json").Hash){throw 'Immutable profile mismatch'}
    $profiles[$variant]=@{path=$path;sha256=(Get-FileHash -LiteralPath $path).Hash.ToLowerInvariant()}
    $report="$local/cases/buddha-v1/$($historical[$variant])/report.json"
    if(Test-Path -LiteralPath $report){$evidence[$variant]=@{path=$report;sha256=(Get-FileHash -LiteralPath $report).Hash.ToLowerInvariant()}}
}
$config=[ordered]@{schema_version=1;runtime_dir=[IO.Path]::GetFullPath($RuntimeDir);staging_root=[IO.Path]::GetFullPath($StagingRoot);
    read_roots=@($ReadRoots|ForEach-Object{(Resolve-Path -LiteralPath $_).Path});write_roots=@([IO.Path]::GetFullPath($ProjectsRoot));
    minimum_free_bytes=2147483648;profiles=$profiles;qualification_1a=$evidence;
    validator_sha256=(Get-FileHash -LiteralPath "$repo/tests/e2e/check_master.py").Hash.ToLowerInvariant()}
$path=Join-Path $RuntimeDir 'config.json'
if(Test-Path -LiteralPath $path){throw "Configuration already exists, preserved at $path"}
$config|ConvertTo-Json -Depth 8|Set-Content -LiteralPath $path -Encoding utf8NoBOM
Write-Output "Configuration: $path"
Write-Output "Start explicitly: $repo/out/build-1b/obliqforge-worker.exe --config $path"

