[CmdletBinding()]
param([Parameter(Mandatory)][Alias('Profile')][ValidateSet('cpu','cuda')][string]$Variant,[switch]$SideBySide)
$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot
$base = Join-Path $project '.local/openmvs'
$work = if ($SideBySide) { Join-Path $base 'color-diagnostic' } else { $base }
$out = Join-Path $work "bin/$Variant"
$receipts = Join-Path $work "receipts/$Variant"
New-Item -ItemType Directory -Force $receipts | Out-Null
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio/Installer/vswhere.exe'
$vs = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
$dumpbin = @(Get-ChildItem -Path "$vs/VC/Tools/MSVC/14.50.*/bin/Hostx64/x64/dumpbin.exe")[0].FullName
$dirs = @("$base/deps/Library/bin")
if ($Variant -eq 'cuda') { $dirs += @("$base/cuda/bin","$base/cuda/bin/x64") }
$seen = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
$system = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
$queue = [Collections.Generic.Queue[string]]::new()
Get-ChildItem $out -Filter '*.exe' | ForEach-Object { $queue.Enqueue($_.FullName) }
while ($queue.Count) {
    $binary = $queue.Dequeue()
    $imports = & $dumpbin /nologo /dependents $binary
    if ($LASTEXITCODE) { throw "Cannot inspect imports of $binary." }
    $names = @($imports | ForEach-Object { if ($_ -match '^\s+([\w.-]+\.dll)\s*$') { $Matches[1] } })
    # Windows BLAS shim DLLs may forward exports without listing their backend as an import.
    $exports = & $dumpbin /nologo /exports $binary
    if ($LASTEXITCODE) { throw "Cannot inspect forwarded exports of $binary." }
    $names += @($exports | ForEach-Object {
        if ($_ -match '\(forwarded to (.+)\.[^.\s]+\)$') {
            $provider = $Matches[1]
            if ($provider -notlike '*.dll') { $provider += '.dll' }
            $provider
        }
    } | Sort-Object -Unique)
    foreach ($name in $names) {
        if (!$seen.Add($name)) { continue }
        if ($name -match '^(api-ms-|ext-ms-|nvcuda\.dll$|vcomp140\.dll$|msvcp140|vcruntime140|concrt140|ucrtbase\.dll$)') {
            [void]$system.Add($name)
            continue
        }
        $from = $dirs | ForEach-Object { Join-Path $_ $name } | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
        if ($from) {
            Copy-Item -LiteralPath $from -Destination $out -Force
            $queue.Enqueue((Join-Path $out $name))
        } elseif (Test-Path -LiteralPath (Join-Path "$env:SystemRoot/System32" $name)) {
            [void]$system.Add($name)
        } else { throw "Unresolved DLL $name required by $binary." }
    }
}
$hashes = @(Get-ChildItem $out -File | Sort-Object Name | ForEach-Object {
    [ordered]@{name=$_.Name;bytes=$_.Length;sha256=(Get-FileHash -LiteralPath $_.FullName).Hash.ToLowerInvariant()}
})
$lock = Get-Content -Raw "$project/dependencies/openmvs/profile.lock.json" | ConvertFrom-Json
$expectedCommit = ($lock.sources | Where-Object folder -eq 'src').commit
$actualCommit = & git -C "$work/src" rev-parse HEAD
if ($LASTEXITCODE -or $actualCommit -ne $expectedCommit) { throw "Unexpected OpenMVS source revision: $actualCommit" }
$patches = [ordered]@{}
foreach ($patch in $lock.patches) {
    $actualHash = (Get-FileHash -LiteralPath "$project/patches/openmvs/$($patch.name)").Hash.ToLowerInvariant()
    if ($actualHash -ne $patch.sha256) { throw "Patch receipt mismatch: $($patch.name)." }
    $patches[$patch.name] = $actualHash
}
foreach ($file in $lock.patched_files) {
    if ((Get-FileHash -LiteralPath "$work/src/$($file.name)").Hash -ne $file.sha256) {
        throw "Unexpected compiled input: $($file.name). Prepare the locked source tree first."
    }
}
$result = [ordered]@{schema_version=2;profile=$Variant;source_commit=$actualCommit;patches_sha256=$patches;
    files=$hashes;external_windows_libraries=@($system|Sort-Object)}
$result | ConvertTo-Json -Depth 6 | Set-Content -Encoding utf8 "$receipts/binaries.json"
$notices = New-Item -ItemType Directory -Force "$receipts/notices"
Copy-Item "$work/src/LICENSE","$work/src/COPYRIGHT.md" -Destination $notices.FullName
Copy-Item "$base/vcg/LICENSE.txt" -Destination "$notices/vcglib-LICENSE.txt"
Copy-Item "$work/src/libs/Math/LMFit/COPYING" -Destination "$notices/lmfit-COPYING"
$linked = @('eigen','cgal-cpp','libboost-headers','nanoflann')
$packages = Get-ChildItem "$base/deps/conda-meta" -Filter '*.json' | ForEach-Object {
    $record = Get-Content -Raw -LiteralPath $_.FullName | ConvertFrom-Json
    $files = @($record.files | Where-Object { $_ -match '(?i)^Library[/\\]bin[/\\]([^/\\]+\.dll)$' -and $seen.Contains($Matches[1]) })
    if (!$files.Count -and $record.name -notin $linked) { return }
    $licenseSource = $record.extracted_package_dir
    if (!(Test-Path "$licenseSource/info/licenses")) {
        $channel = ([uri]$record.url).AbsolutePath.TrimEnd('/').Split('/')
        $packageDir = $record.name + '-' + $record.version + '-' + $record.build
        $licenseSource = "$base/mamba/pkgs/https/conda.anaconda.org/conda-forge/$($channel[-2])/$packageDir"
    }
    if (Test-Path -LiteralPath "$licenseSource/info/licenses") {
        $noticeDir = New-Item -ItemType Directory -Force "$notices/$($record.name)"
        Get-ChildItem -LiteralPath "$licenseSource/info/licenses" | ForEach-Object {
            Copy-Item -LiteralPath $_.FullName -Destination $noticeDir.FullName -Force -Recurse
        }
    }
    [ordered]@{name=$record.name;version=$record.version;build=$record.build;license=$record.license;url=$record.url;sha256=$record.sha256;files=$files}
}
$packages | ConvertTo-Json -Depth 5 | Set-Content -Encoding utf8 "$receipts/runtime-packages.json"
$tools = 'InterfaceCOLMAP','DensifyPointCloud','ReconstructMesh','TextureMesh'
$probe = New-Item -ItemType Directory -Path (Join-Path $receipts ("probe-" + [guid]::NewGuid().ToString("N")))
Push-Location $probe.FullName
try {
    foreach ($tool in $tools) {
        $log = Join-Path $receipts "$tool-help.txt"
        $console = Join-Path $probe.FullName "$tool-console.txt"
        & (Join-Path $out "$tool.exe") --help *> $console
        $helpStatus = $LASTEXITCODE
        $native = @(Get-ChildItem -LiteralPath $probe.FullName -Filter "$tool-*.log")
        $help = [string](Get-Content -Raw -LiteralPath $console)
        foreach ($file in $native) { $help += [IO.File]::ReadAllText($file.FullName) }
        [IO.File]::WriteAllText($log,$help)
        # This upstream release prints help then exits with EXIT_FAILURE (1).
        if ($helpStatus -notin 0,1 -or $help -notmatch '--input-file') { throw "$tool help failed ($helpStatus). See $log." }
        if ($tool -eq 'DensifyPointCloud') {
            foreach ($arg in '--min-resolution','--max-resolution','--number-views','--iters','--geometric-iters') {
                if (!$help.Contains($arg)) { throw "Missing DensifyPointCloud option $arg." }
            }
            if ($help.Contains('--cuda-device') -ne ($Variant -eq 'cuda')) { throw "Wrong DensifyPointCloud variant." }
        }
    }
} finally { Pop-Location }
