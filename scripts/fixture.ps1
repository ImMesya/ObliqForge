#Requires -Version 5.1
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$lock = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $root 'dependencies/fixture-buddha.json') | ConvertFrom-Json
$store = Join-Path $root '.local/fixture'
$images = Join-Path $store 'images'
$cache = Join-Path $store '.acquiring'

function Test-FixtureImage($path, $entry) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { return $false }
    return ((Get-Item -LiteralPath $path).Length -eq $entry.bytes -and
        (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -eq $entry.sha256)
}

function Assert-FixtureDirectory($path) {
    $entries = @(Get-ChildItem -Force -LiteralPath $path)
    if ($entries.Count -ne 67) { throw "Expected 67 entries in $path" }
    foreach ($entry in $lock.images) {
        if (-not (Test-FixtureImage (Join-Path $path $entry.name) $entry)) {
            throw "Fixture verification failed for $($entry.name)"
        }
    }
}

if ($lock.images.Count -ne 67 -or ($lock.images.name | Sort-Object -Unique).Count -ne 67) {
    throw 'Invalid Buddha fixture manifest'
}
foreach ($entry in $lock.images) {
    if ($entry.name -notmatch '^[0-9]{5}\._c\.png$' -or $entry.sha256 -notmatch '^[0-9a-f]{64}$') {
        throw 'Invalid image name or hash in fixture manifest'
    }
}
if (Test-Path -LiteralPath $images) {
    Assert-FixtureDirectory $images
    Write-Output "Verified 67 existing photographs (offline): $images"
    return
}
[void][IO.Directory]::CreateDirectory($cache)
Add-Type -AssemblyName System.Net.Http
$client = [Net.Http.HttpClient]::new()
try {
    $client.Timeout = [TimeSpan]::FromMinutes(5)
    for ($first = 0; $first -lt $lock.images.Count; $first += 4) {
        $last = [Math]::Min($first + 3, $lock.images.Count - 1)
        $pending = foreach ($entry in $lock.images[$first..$last]) {
            $path = Join-Path $cache $entry.name
            if (Test-FixtureImage $path $entry) { continue }
            $url = "$($lock.source)/$($lock.directory)/$($entry.name)"
            Write-Host "$url  SHA-256 $($entry.sha256)"
            [pscustomobject]@{ Path = $path; Entry = $entry; Download = $client.GetByteArrayAsync($url) }
        }
        foreach ($item in $pending) {
            $bytes = $item.Download.GetAwaiter().GetResult()
            $hash = [Security.Cryptography.SHA256]::Create()
            try {
                $digest = [BitConverter]::ToString($hash.ComputeHash($bytes)).Replace('-', '')
            } finally { $hash.Dispose() }
            if ($bytes.Length -ne $item.Entry.bytes -or $digest -ne $item.Entry.sha256) {
                throw "Unexpected download contents for $($item.Entry.name)"
            }
            [IO.File]::WriteAllBytes($item.Path, $bytes)
        }
    }
    Assert-FixtureDirectory $cache
    [IO.Directory]::Move($cache, $images)
} finally { $client.Dispose() }
Write-Output "Verified 67 photographs: $images"
