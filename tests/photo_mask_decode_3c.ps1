[CmdletBinding()]
param([Parameter(Mandatory)][string]$Image)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$bitmap = [Drawing.Bitmap]::new([IO.Path]::GetFullPath($Image))
try {
    if ($bitmap.Width -gt 512 -or $bitmap.Height -gt 512) { throw 'Small fixture decoder limit exceeded.' }
    $rows = [Collections.Generic.List[object]]::new()
    for ($y = 0; $y -lt $bitmap.Height; $y++) {
        $row = [Collections.Generic.List[int]]::new()
        for ($x = 0; $x -lt $bitmap.Width; $x++) {
            $color = $bitmap.GetPixel($x, $y)
            $row.Add([int]$color.R)
            $row.Add([int]$color.G)
            $row.Add([int]$color.B)
        }
        $rows.Add($row.ToArray())
    }
    @{width=$bitmap.Width; height=$bitmap.Height; rows=$rows.ToArray()} | ConvertTo-Json -Depth 5 -Compress
} finally { $bitmap.Dispose() }
