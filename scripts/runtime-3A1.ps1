#Requires -Version 7.2
param()
. "$PSScriptRoot/toolchain.ps1"
$runtime = "$local/runtime-3A1"
if (Test-Path -LiteralPath "$runtime/config.json") { throw 'Existing 3A.1 runtime preserved' }
$config = Get-Content -LiteralPath "$local/runtime-3A/config.json" -Raw | ConvertFrom-Json -AsHashtable
$config.runtime_dir = $runtime
$config.staging_root = "$local/staging-3A1"
$config.write_roots += "$local/projects-3A1"
foreach ($dir in @($runtime, $config.staging_root, "$local/projects-3A1")) {
    [void][IO.Directory]::CreateDirectory($dir)
}
# Keep exactly the previous pinned processing package and policies: this iteration
# changes publication/verification in the native worker, not geometry or baking.
foreach ($entry in $config.processing.script_sha256.GetEnumerator()) {
    if ((Get-FileHash -LiteralPath (Join-Path $config.processing.scripts_root $entry.Key)).Hash -ne $entry.Value) {
        throw "Pinned processing package changed: $($entry.Key)"
    }
}
if ((Get-FileHash -LiteralPath $config.processing.blender.path).Hash -ne $config.processing.blender.sha256) {
    throw 'Pinned Blender changed'
}
$config | ConvertTo-Json -Depth 100 | Set-Content -LiteralPath "$runtime/config.json" -Encoding utf8NoBOM
Write-Output "$runtime/config.json"
