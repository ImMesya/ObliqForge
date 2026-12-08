#Requires -Version 7.2
param(
    [Parameter(Mandatory)][string]$SdkDirectory,
    [Parameter(Mandatory)][string]$OutputDirectory,
    [string]$Repository,
    [string]$QtArchives,
    [string]$RedistDirectory,
    [string]$LocalCpuProfile,
    [switch]$DesktopOnlySmoke,
    [ValidateRange(1, 16)][int]$Jobs = 3
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$project = Split-Path $PSScriptRoot
$sdk = (Resolve-Path -LiteralPath $SdkDirectory).Path
$qt = Join-Path $sdk 'install'
$output = [IO.Path]::GetFullPath($OutputDirectory)
if (Test-Path -LiteralPath $output) { throw "Choose a new release output directory: $output" }
if ($IsWindows) {
    $platform = 'windows-x64'
    if ($LocalCpuProfile -and !$RedistDirectory) {
        $RedistDirectory = Get-ChildItem -LiteralPath (Join-Path $env:VCToolsRedistDir 'x64') -Directory |
            Where-Object Name -Match '^Microsoft\.VC[0-9]+\.CRT$' | Select-Object -ExpandProperty FullName -First 1
    }
} elseif ($IsLinux) {
    $platform = 'linux-x64'
} else { throw 'Supported release platforms are Windows and Linux x64.' }
if ([Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne 'X64') { throw 'Requires an x64 build host' }

$match = Select-String -LiteralPath "$project/CMakeLists.txt" -Pattern '^project\(ObliqForge VERSION ([0-9.]+) '
if (!$match) { throw 'Missing ObliqForge version' }
$version = $match.Matches[0].Groups[1].Value
if ($env:GITHUB_REF_TYPE -eq 'tag' -and $env:GITHUB_REF_NAME -ne "v$version") {
    throw "Tag must match the application version v$version"
}
$build = Join-Path $output 'build'
$stage = Join-Path $output 'stage'
$archives = Join-Path $output 'archives'
[void][IO.Directory]::CreateDirectory($output)
$previousPath = $env:PATH
$previousPluginPath = $env:QT_PLUGIN_PATH
$python = if ($IsWindows) { 'python' } else { 'python3' }
Push-Location $project
try {
    cmake --preset release-x64 -B $build "-DCMAKE_PREFIX_PATH=$qt" "-DOBLIQFORGE_RELEASE_REPOSITORY=$Repository"
    $targets = @('obliqforge', 'obliqforge-worker', 'obliqforge-cli', 'obliqforge-reconstruct', 'obliqforge-update-test', 'obliqforge-setup-test')
    if ($IsLinux) { $targets += 'obliqforge-process-test' }
    cmake --build $build --parallel $Jobs --target @targets
    if ($IsWindows) { $env:PATH = "$qt/bin;$previousPath" }
    $env:QT_PLUGIN_PATH = Join-Path $qt 'plugins'
    ctest --test-dir $build -R '^(studio_setup|studio_updates|linux_process_tree)$' --output-on-failure
    $env:PATH = $previousPath
    $env:QT_PLUGIN_PATH = $previousPluginPath
    cmake --install $build --prefix $stage
    $arguments = @('--stage', $stage, '--qt', $qt, '--sdk', $sdk, '--output', $archives, '--platform', $platform, '--version', $version)
    if ($QtArchives) { $arguments += @('--qt-archives', (Resolve-Path -LiteralPath $QtArchives).Path) }
    if ($LocalCpuProfile) {
        if (!$IsWindows) { throw 'The local portable CPU package requires Windows x64' }
        $arguments += @('--redist', $RedistDirectory, '--local-cpu-profile', (Resolve-Path -LiteralPath $LocalCpuProfile).Path)
    }
    & $python "$PSScriptRoot/package-release.py" @arguments
    if ($LocalCpuProfile) {
        $env:PATH = "$qt/bin;$previousPath"
        & "$build/obliqforge-setup-test.exe" --check-cpu $stage
        $env:PATH = $previousPath
    }
    $archive = Get-ChildItem -LiteralPath $archives -File | Select-Object -First 1
    $smokeArguments = @($archive.FullName)
    if ($DesktopOnlySmoke) { $smokeArguments += '--desktop-only' }
    & $python "$PSScriptRoot/check-release.py" @smokeArguments
} finally {
    $env:PATH = $previousPath
    $env:QT_PLUGIN_PATH = $previousPluginPath
    Pop-Location
}
