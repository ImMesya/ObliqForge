#Requires -Version 5.1
param([Parameter(Mandatory)][string]$BlenderPath)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$blender = (Resolve-Path -LiteralPath $BlenderPath).Path
$validator = Join-Path $root 'tests/e2e/check_master.py'
$run = Join-Path $root ('.local/fixture/validator-tests/' + [guid]::NewGuid().ToString('N'))
$valid = [IO.Directory]::CreateDirectory((Join-Path $run 'valid')).FullName

# A tetrahedron missing its base and a disconnected triangle exercise two open rims.
$obj = @'
mtllib master.mtl
v 0 0 0
v 1 0 0
v 0 1 0
v 0 0 1
v 1.2 0 0
v 1.2 1 0
v 1.2 0 1
vt 0 0
vt 1 0
vt 0 1
usemtl diffuse
f 1/1 3/2 4/3
f 1/1 4/2 2/3
f 2/1 4/2 3/3
f 5/1 6/2 7/3
'@
$mtl = ('newmtl diffuse','Kd 1 1 1','d 1.0','map_Kd atlas.png') -join [Environment]::NewLine
[IO.File]::WriteAllText((Join-Path $valid 'master.obj'), $obj)
[IO.File]::WriteAllText((Join-Path $valid 'master.mtl'), $mtl)
Add-Type -AssemblyName System.Drawing
$bitmap = [Drawing.Bitmap]::new(16, 16)
$graphics = [Drawing.Graphics]::FromImage($bitmap)
try {
    $graphics.Clear([Drawing.Color]::Tomato)
    $graphics.FillRectangle([Drawing.Brushes]::Gold, 0, 0, 8, 8)
    $graphics.FillRectangle([Drawing.Brushes]::Gold, 8, 8, 8, 8)
    $bitmap.Save((Join-Path $valid 'atlas.png'), [Drawing.Imaging.ImageFormat]::Png)
} finally { $graphics.Dispose(); $bitmap.Dispose() }

function Invoke-Validation($dir, $expectSuccess) {
    $path = Join-Path $dir 'master.obj'
    # Use one process with the same launch contract as the reconstruction.
    $saved = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        & $blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python $validator -- $path *> (Join-Path $dir 'blender.log')
        $result = $LASTEXITCODE
    } finally { $ErrorActionPreference = $saved }
    $report = Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $dir 'validation.json') | ConvertFrom-Json
    if (($result -eq 0) -ne $expectSuccess -or ($report.status -eq 'passed') -ne $expectSuccess) {
        throw "Unexpected validator outcome at $dir (exit $result, status $($report.status))"
    }
    return $report
}

$report = Invoke-Validation $valid $true
if ($report.geometry.boundary_closed_loops -ne 2 -or $report.geometry.components_via_shared_vertices -ne 2 -or
    $report.geometry.boundary_edges -ne 6 -or $report.geometry.degenerate_faces -ne 0 -or
    $report.previews.Count -ne 6 -or $report.atlas_sizes.'atlas.png'[0] -ne 16 -or $report.units -ne 'unknown' -or
    $report.shader_opacity.diffuse -ne 1 -or @($report.previews | Where-Object lighting -eq FLAT).Count -ne 3) {
    throw "Incorrect topology, atlas or preview report at $valid"
}
$matchingPixels = 0
foreach ($preview in $report.previews | Where-Object mode -eq textured) {
    $previewFile = [Drawing.Bitmap]::new((Join-Path $valid $preview.path))
    try {
        for ($y = 6; $y -lt $previewFile.Height; $y += 12) {
            for ($x = 6; $x -lt $previewFile.Width; $x += 12) {
                $rgb = $previewFile.GetPixel($x,$y)
                if ($rgb.R -ge 248 -and [Math]::Abs([int]$rgb.G - 99) -le 8 -and [Math]::Abs([int]$rgb.B - 71) -le 8) {
                    ++$matchingPixels
                }
            }
        }
    } finally { $previewFile.Dispose() }
}
if ($matchingPixels -lt 10) { throw "Expected unlit atlas swatch (255,99,71) in textured previews at $valid" }
$dark = [IO.Directory]::CreateDirectory((Join-Path $run 'dark-generic')).FullName
foreach ($name in @('master.mtl','master.obj')) { Copy-Item (Join-Path $valid $name) -Destination $dark }
$black = [Drawing.Bitmap]::new(16,16)
$paint = [Drawing.Graphics]::FromImage($black)
try {
    $paint.Clear([Drawing.Color]::FromArgb(12,12,12))
    $black.Save((Join-Path $dark 'atlas.png'), [Drawing.Imaging.ImageFormat]::Png)
} finally { $paint.Dispose(); $black.Dispose() }
$darkReport = Invoke-Validation $dark $true
if ($darkReport.occupied_uv_color.'near_black_fraction_below_0.08' -lt 0.99) {
    throw "Generic dark material diagnostics failed at $dark"
}
foreach ($case in @('index', 'uv', 'nan', 'undefined-material', 'escape', 'damaged-atlas', 'transparent-Tr', 'partial-d')) {
    $dir = [IO.Directory]::CreateDirectory((Join-Path $run $case)).FullName
    foreach ($name in @('master.mtl', 'atlas.png')) {
        Copy-Item -LiteralPath (Join-Path $valid $name) -Destination $dir
    }
    $bad = switch ($case) {
        'index' { $obj.Replace('f 1/1', 'f 100/1') }
        'uv' { $obj.Replace('f 1/1', 'f 1') }
        'nan' { $obj.Replace('v 1 0 0', 'v NaN 0 0') }
        'undefined-material' { $obj.Replace('usemtl diffuse', 'usemtl missing') }
        'escape' { $obj.Replace('mtllib master.mtl', 'mtllib ../valid/master.mtl') }
        'damaged-atlas' { [IO.File]::WriteAllText((Join-Path $dir 'atlas.png'), 'broken'); $obj }
        'transparent-Tr' { [IO.File]::WriteAllText((Join-Path $dir 'master.mtl'), $mtl.Replace('d 1.0','Tr 1.0')); $obj }
        'partial-d' { [IO.File]::WriteAllText((Join-Path $dir 'master.mtl'), $mtl.Replace('d 1.0','d 0.5')); $obj }
    }
    [IO.File]::WriteAllText((Join-Path $dir 'master.obj'), $bad)
    $failed = Invoke-Validation $dir $false
    Write-Output "$case -> $($failed.error)"
}
Write-Output "Validator smoke checks passed. Logs and reports: $run"
