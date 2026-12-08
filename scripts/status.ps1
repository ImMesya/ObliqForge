param([Parameter(Mandatory)][string]$RunDir)
$ErrorActionPreference='Stop'
$report=Get-Content -Raw -LiteralPath (Join-Path $RunDir 'report.json')|ConvertFrom-Json
if($report.state -in 'running','validating'){
    $owner=Get-Process -Id $report.pid -ErrorAction SilentlyContinue
    if(-not $owner -or $owner.Path -ne [IO.Path]::GetFullPath($report.host_executable) -or
        $owner.StartTime.ToUniversalTime() -gt ([datetimeoffset]$report.started_utc).UtcDateTime) {
        $report.state='interrupted'
        $report|Add-Member -NotePropertyName error -NotePropertyValue 'Harness exited before terminal report'
        foreach($stage in $report.stages){if($stage.state -eq 'running'){$stage.state='interrupted'}}
    }
}
$report|ConvertTo-Json -Depth 12
