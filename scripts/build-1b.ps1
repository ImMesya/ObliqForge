#Requires -Version 7.2
param([int]$Jobs=3,[switch]$SkipDesktop,[switch]$DeployOnly,[ValidateSet('win-1b','win-1b1')][string]$Preset='win-1b')
. "$PSScriptRoot/toolchain.ps1"
Use-Compiler
Push-Location $repo
try {
    if(-not $DeployOnly){
        $desktop=if($SkipDesktop){'OFF'}else{'ON'}
        & cmake --preset $Preset "-DOBLIQ_BUILD_DESKTOP=$desktop"
        & cmake --build --preset $Preset --parallel $Jobs
    }
    $install="$local/qt-1b/install"
    $destination=if($Preset -eq 'win-1b1'){"$repo/out/build-1b1"}else{"$repo/out/build-1b"}
    function Copy-ChangedFile([string]$Source,[string]$Target){
        if((Test-Path -LiteralPath $Target) -and (Get-FileHash -LiteralPath $Source).Hash -eq (Get-FileHash -LiteralPath $Target).Hash){return}
        [void][IO.Directory]::CreateDirectory((Split-Path $Target))
        Copy-Item -LiteralPath $Source -Destination $Target -Force
    }
    Get-ChildItem -LiteralPath "$install/bin" -Filter *.dll | ForEach-Object {Copy-ChangedFile $_.FullName (Join-Path $destination $_.Name)}
    foreach($folder in @('plugins','qml')){
        if(Test-Path -LiteralPath "$install/$folder"){
            Get-ChildItem -LiteralPath "$install/$folder" -Recurse -File|ForEach-Object {
                $relative=[IO.Path]::GetRelativePath($install,$_.FullName)
                Copy-ChangedFile $_.FullName (Join-Path $destination $relative)
            }
        }
    }
    @('[Paths]','Prefix=.','Plugins=plugins','QmlImports=qml') | Set-Content -LiteralPath "$destination/qt.conf" -Encoding ascii
    & ctest --preset $Preset -R 'invalid_arguments|failure_reports' --output-on-failure
} finally { Pop-Location }

