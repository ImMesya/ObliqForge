#Requires -Version 7.2
param([switch]$RefreshProcessing)
. "$PSScriptRoot/toolchain.ps1"
$runtime = "$local/runtime-3B"
$path = "$runtime/config.json"
if ((Test-Path -LiteralPath $path) -and -not $RefreshProcessing) { throw 'Existing3B runtime preserved; explicit RefreshProcessing requires an idle owned worker' }
$config = Get-Content "$local/runtime-3A1/config.json" -Raw | ConvertFrom-Json -AsHashtable
$config.runtime_dir = $runtime
$config.staging_root = "$local/staging-3B"
$config.write_roots = @("$local/projects-3B", "$local/projects-1b1", "$local/projects-2")
$config.read_roots += "$local/fixtures-3B"
foreach ($dir in @($runtime,$config.staging_root,"$local/fixtures-3B") + $config.write_roots) { [void][IO.Directory]::CreateDirectory($dir) }
if ((Get-FileHash -LiteralPath $config.processing.blender.path).Hash -ne $config.processing.blender.sha256) { throw 'Pinned Blender changed' }
if ((Get-FileHash -LiteralPath "$repo/src/processing/criteria.json").Hash -ne 'b02bf6c42fd115b0d8adb75fe23842a98ed75a5a0a1c5a4a571212351c72989d') { throw 'Frozen criteria changed' }
$package = "$local/processing-packages/$([guid]::NewGuid())"
[void][IO.Directory]::CreateDirectory($package)
$hashes = [ordered]@{}
Get-ChildItem "$repo/src/processing" -File | Where-Object { $_.Extension -in '.py','.json' } | Sort-Object Name | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination "$package/$($_.Name)"
    $hashes[$_.Name] = (Get-FileHash -LiteralPath "$package/$($_.Name)").Hash.ToLowerInvariant()
}
if (-not $hashes.Contains('lod_pipeline.py')) { throw 'LOD processing adapter missing' }
if (Test-Path -LiteralPath $path) { Copy-Item -LiteralPath $path -Destination "$package/runtime-config-before.json" }
$config.processing.scripts_root = $package
$config.processing.script_sha256 = $hashes
$config | ConvertTo-Json -Depth 100 | Set-Content -LiteralPath $path -Encoding utf8NoBOM
@{state='prepared';package=$package;configuration=$path;created_utc=[datetime]::UtcNow.ToString('o');script_sha256=$hashes;blender=$config.processing.blender} | ConvertTo-Json -Depth 30 | Set-Content "$package/package-receipt.json" -Encoding utf8NoBOM
Write-Output $path
