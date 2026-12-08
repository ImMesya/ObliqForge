#Requires -Version 7.2
param([int]$Jobs=2,[switch]$SkipDesktop,[switch]$DeployOnly,[ValidateSet('win-3D','win-blender-settings','win-guided','win-studio')][string]$Preset='win-3D')
. "$PSScriptRoot/toolchain.ps1"
Use-Compiler
Push-Location $repo
try {
    if(-not $DeployOnly){
        $desktop=if($SkipDesktop){'OFF'}else{'ON'}
        & cmake --preset $Preset "-DOBLIQ_BUILD_DESKTOP=$desktop"
        if($LASTEXITCODE){throw 'Stage 3D CMake configure failed'}
        & cmake --build --preset $Preset --parallel $Jobs
        if($LASTEXITCODE){throw 'Stage 3D build failed'}
    }
    $install="$local/qt-1b/install";$destination=Join-Path "$repo/out" ($Preset -replace "^win-", "build-")
    function Copy-ChangedFile([string]$Source,[string]$Target){
        if((Test-Path -LiteralPath $Target) -and (Get-FileHash -LiteralPath $Source).Hash -eq (Get-FileHash -LiteralPath $Target).Hash){return}
        [void][IO.Directory]::CreateDirectory((Split-Path $Target))
        Copy-Item -LiteralPath $Source -Destination $Target -Force
    }
    Get-ChildItem "$install/bin" -Filter '*.dll'|ForEach-Object {Copy-ChangedFile $_.FullName (Join-Path $destination $_.Name)}
    foreach($folder in 'plugins','qml'){
        Get-ChildItem "$install/$folder" -Recurse -File|ForEach-Object{
            Copy-ChangedFile $_.FullName (Join-Path $destination ([IO.Path]::GetRelativePath($install,$_.FullName)))
        }
    }
    if(Test-Path "$repo/src/processing"){
        Get-ChildItem "$repo/src/processing" -File|Where-Object {$_.Extension -in '.py','.json'}|ForEach-Object{
            Copy-ChangedFile $_.FullName "$destination/processing/$($_.Name)"
        }
        & python "$PSScriptRoot/stage-scan-package.py" $destination
        if($LASTEXITCODE){throw 'Scan package staging failed'}
    }
    @('[Paths]','Prefix=.','Plugins=plugins','QmlImports=qml')|Set-Content "$destination/qt.conf" -Encoding ascii
    $logDir="$destination/test-logs/$([guid]::NewGuid())"
    New-Item -ItemType Directory -Path $logDir|Out-Null
    & ctest --preset $Preset -R 'invalid_arguments|failure_reports' --output-on-failure --output-log "$logDir/ctest.log"
    if($LASTEXITCODE){throw 'Stage 3D CTest checks failed'}
}finally{Pop-Location}



