param([switch]$RC2,[switch]$RC3,[switch]$RC4,[switch]$RC5,[ValidateRange(2,9999)][int]$Candidate,
      [ValidateRange(2,9999)][int]$FromCandidate)
$ErrorActionPreference='Stop'
$desktop=Split-Path -Parent $PSScriptRoot
if ($FromCandidate -and (!$Candidate -or $FromCandidate -ge $Candidate)) { throw 'Select an earlier FromCandidate and a later Candidate.' }
if (!$RC2 -and !$RC3 -and !$RC4 -and !$RC5 -and !$Candidate) {
    $title=Get-Content -LiteralPath (Join-Path $desktop 'usage.txt') -Encoding UTF8 -TotalCount 1
    if ($title -match ' RC([1-9][0-9]*)$') { throw "Select -Candidate $($Matches[1]) explicitly. The release folder can contain an older package." }
}
$folder=Join-Path $desktop ('.build/upgrade-'+[guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $folder | Out-Null
$target=Join-Path $folder 'app'
New-Item -ItemType Directory -Path $target | Out-Null
$compiler=Join-Path $desktop '.build/install-tools/inno-7.1.1/ISCC.exe'
$old=Join-Path $desktop 'release/PaoPaoArchive'
$release=Join-Path $desktop 'release/PaoPaoArchive-1.4.0-win-x64.zip'
if($RC2 -or $RC3 -or $RC4 -or $RC5 -or $Candidate){
    if (!$Candidate) { $candidate=if($RC5){5}elseif($RC4){4}elseif($RC3){3}else{2} }
    if($candidate -gt 2){
        $previous=if ($FromCandidate) { $FromCandidate } else { $candidate-1 }
        $release=Join-Path $desktop "candidates/1.4.0-RC$previous/PaoPaoArchive-1.4.0-RC$previous-win-x64.zip"
        $previousSums=Join-Path (Split-Path -Parent $release) 'SHA256SUMS.txt'
        if ((Get-Content -LiteralPath $previousSums) -notcontains "$((Get-FileHash -LiteralPath $release).Hash)  $([IO.Path]::GetFileName($release))") {
            throw "Previous candidate ZIP hash mismatch: $release"
        }
        Write-Output "Isolated upgrade RC$previous to RC$candidate"
    }
    $prior=Join-Path $folder 'prior'
    Expand-Archive -LiteralPath $release -DestinationPath $prior
    $old=Join-Path $prior 'PaoPaoArchive'
    $release=Join-Path $desktop "candidates/1.4.0-RC$candidate/PaoPaoArchive-1.4.0-RC$candidate-win-x64.zip"
    $manifest=Join-Path (Split-Path -Parent $release) 'SHA256SUMS.txt'
    if ((Get-Content -LiteralPath $manifest) -notcontains "$((Get-FileHash -LiteralPath $release).Hash)  $([IO.Path]::GetFileName($release))") {
        throw "Candidate ZIP hash mismatch: $release"
    }
}
Expand-Archive -LiteralPath $release -DestinationPath $folder
$new=Join-Path $folder 'PaoPaoArchive'
$shortcut=Join-Path $target '泡泡档案馆.lnk'
$original=Join-Path $folder 'original.lnk'
$wsh=New-Object -ComObject WScript.Shell
foreach($step in 'before','after'){
    $src=if($step -eq 'before'){$old}else{$new}
    $v=if($step -eq 'before' -and !$candidate){'1.3.9'}else{'1.4.0'}
    if(!(Get-Content (Join-Path $src '_internal/frontend/dist/index.html') -Raw).Contains("content=`"$v`"")){throw 'Unexpected source version'}
    $labels=@('/DVerification')
    if (Test-Path -LiteralPath (Join-Path $src '使用教程.html')) { $labels+='/DBundledGuide' }
    if($candidate -and $step -eq 'after') { $labels+="/DCandidateLabel=RC$candidate" }
    & $compiler '/Qp' @labels "/DReleaseVersion=$v" "/DSourcePackage=$src" "/O$folder" "/Fsetup-$step" (Join-Path $desktop 'installer.iss') | Out-Null
    if($LASTEXITCODE){throw 'Installer failed to build'}
    $p=Start-Process -FilePath (Join-Path $folder "setup-$step.exe") -ArgumentList @('/VERYSILENT','/NORESTART','/SUPPRESSMSGBOXES',('/DIR="{0}"' -f $target)) -WindowStyle Hidden -PassThru -Wait
    if($p.ExitCode -ne 0){throw "Install failed $($p.ExitCode)"}
    if($step -eq 'before'){Copy-Item -LiteralPath $shortcut -Destination $original}
    $exe=$wsh.CreateShortcut($original).TargetPath
    if($exe -ne (Join-Path $target 'PaoPaoArchive.exe')){throw 'Shortcut target changed'}
    if((Get-FileHash $exe).Hash -ne (Get-FileHash (Join-Path $src 'PaoPaoArchive.exe')).Hash){throw 'Executable mismatch'}
    if(!(Get-Content (Join-Path $target '_internal/frontend/dist/index.html') -Raw).Contains("content=`"$v`"")){throw 'Installed UI mismatch'}
    if((Get-FileHash "$target/_internal/frontend/dist/index.html").Hash -ne (Get-FileHash "$src/_internal/frontend/dist/index.html").Hash){throw 'UI build mismatch'}
    if ($labels -contains '/DBundledGuide' -and (Get-FileHash "$target/使用教程.html").Hash -ne (Get-FileHash "$src/使用教程.html").Hash) {throw 'Tutorial mismatch'}
    $report=Join-Path $folder "$step-$v.json"
    $data=Join-Path $folder 'test-data'
    $p=Start-Process -FilePath $exe -ArgumentList @('--gui-smoke-test',('"{0}"' -f $report),'--data-dir',('"{0}"' -f $data)) -WindowStyle Hidden -PassThru -Wait
    $state=Get-Content $report -Raw|ConvertFrom-Json
    if($p.ExitCode -ne 0 -or !$state.ok -or !$state.webview2 -or !$state.tray){throw 'GUI smoke failed'}
    Write-Output "$v original shortcut target, executable, UI, WebView2 and tray OK"
}
Write-Output $folder
