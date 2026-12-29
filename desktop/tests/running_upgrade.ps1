# Verify a real Windows executable lock, the installer's retry, and the
# original shortcut in a disposable copy of the previous candidate.
param([Parameter(Mandatory)][string]$Evidence, [switch]$Interactive)
$ErrorActionPreference='Stop'
$desktop=Split-Path -Parent $PSScriptRoot
$build=[IO.Path]::GetFullPath((Join-Path $desktop '.build'))+'\'
$previous=[IO.Path]::GetFullPath((Get-Content -LiteralPath "$Evidence/upgrade.log" -Last 1))
$wizard=[IO.Path]::GetFullPath((Get-Content -LiteralPath "$Evidence/安装向导.log" -First 1))
if(!$previous.StartsWith($build+'upgrade-') -or !$wizard.StartsWith($build+'wizard-')) {throw 'Not an isolated upgrade test'}
$testScript=Get-Content -Raw -LiteralPath "$wizard/test.iss"
if(!$testScript.Contains('PaoPaoArchiveVerification') -or !$testScript.Contains('--gui-smoke-test')){throw 'Verification script missing'}
$folder=Join-Path $desktop ('.build/running-'+[guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $folder | Out-Null
$target=Join-Path $folder 'app'
Copy-Item -LiteralPath "$previous/prior/PaoPaoArchive" -Destination $target -Recurse
Copy-Item -LiteralPath "$desktop/installed.flag" -Destination $target
Copy-Item -LiteralPath "$previous/original.lnk" -Destination "$folder/original.lnk"
$oldPath=Join-Path $target 'PaoPaoArchive.exe'
$shell=New-Object -ComObject WScript.Shell
$link=$shell.CreateShortcut("$folder/original.lnk")
$link.TargetPath=$oldPath
$link.WorkingDirectory=$target
$link.Save()
$oldHash=(Get-FileHash -LiteralPath $oldPath).Hash
$newHash=(Get-FileHash -LiteralPath "$previous/PaoPaoArchive/PaoPaoArchive.exe").Hash
if($oldHash -eq $newHash){throw 'Need distinct candidates'}
$env:YOG_ARCHIVE_DATA=Join-Path $folder 'test-data'
$report=Join-Path $folder 'before.json'
$after=Join-Path $folder 'after.json'
$installer=Join-Path $wizard 'wizard.exe'
function Invoke-PrivateArchiveUpdate([string]$Stage) {
    $journal=Join-Path $folder "$Stage.log"
    $argsForTest=@('/SP-','/NORESTART','/VERYSILENT','/SUPPRESSMSGBOXES',('/DIR="{0}"' -f $target),('/LOG="{0}"' -f $journal))
    if($Interactive){$argsForTest=@($argsForTest | Where-Object {$_ -notin '/VERYSILENT','/SUPPRESSMSGBOXES'})}
    $setup=Start-Process -FilePath $installer -ArgumentList $argsForTest -WindowStyle Hidden -PassThru -Wait
    $script:exitCode=$setup.ExitCode
    $script:log=Get-Content -LiteralPath $journal -Raw -Encoding UTF8
}
Write-Output $folder
$old=Start-Process -FilePath $oldPath -ArgumentList @('--gui-smoke-test',('"{0}"' -f $report)) -WorkingDirectory $target -WindowStyle Hidden -PassThru
try {
    if ($old.HasExited) {throw 'Old launcher exited too early'}
    Invoke-PrivateArchiveUpdate running
} finally {
    if(!$old.WaitForExit(45000)){throw 'Old smoke test did not exit naturally'}
}
$before=Get-Content -LiteralPath $report -Raw -Encoding UTF8 | ConvertFrom-Json
if($old.ExitCode -ne 0 -or !$before.webview2 -or !$before.tray){throw 'Old WebView2 failed'}
if(!$log.Contains('Waiting for program file')){throw 'Could not reproduce the running executable lock'}
Write-Output "Running application detected. Old WebView2 and tray completed normally. Setup exit $exitCode."
if ($Interactive) {
    if($exitCode -ne 0 -or !$log.Contains('Continuing the confirmed update')){throw 'No automatic continuation'}
    Write-Output 'Interactive update continued after natural exit without a second click.'
    $deadline=[datetime]::UtcNow.AddSeconds(45)
    while(!(Test-Path -LiteralPath "$target/interactive.json") -and [datetime]::UtcNow -lt $deadline) {Start-Sleep -Milliseconds 200}
    $automatic=Get-Content "$target/interactive.json" -Raw -Encoding UTF8 | ConvertFrom-Json
    if (!$automatic.tray -or !$automatic.webview2){throw 'Interactive auto-launch missing'}
}
if($exitCode -ne 0){
    if(!$log.Contains('旧版仍在运行') -or (Test-Path -LiteralPath "$target/upgrade.pending") -or
        (Get-FileHash -LiteralPath $oldPath).Hash -ne $oldHash){throw 'Old program changed or incorrect error'}
    Write-Output 'Blocked before replacing files. Retrying after natural exit.'
    Invoke-PrivateArchiveUpdate retry
}
if($exitCode -ne 0 -or !(Test-Path -LiteralPath "$target/upgrade.pending")){throw 'Upgrade failed after natural exit'}
$fromLink=$shell.CreateShortcut("$folder/original.lnk").TargetPath
if($fromLink -ne $oldPath -or (Get-FileHash -LiteralPath $fromLink).Hash -ne $newHash){throw 'Old shortcut did not resolve to new version'}
$new=Start-Process -FilePath $fromLink -ArgumentList @('--gui-smoke-test',('"{0}"' -f $after)) -WorkingDirectory $target -WindowStyle Hidden -PassThru -Wait
$state=Get-Content -LiteralPath $after -Raw -Encoding UTF8 | ConvertFrom-Json
if($new.ExitCode -ne 0 -or !$state.webview2 -or !$state.tray -or $state.data_dir -ne $env:YOG_ARCHIVE_DATA){throw 'Updated WebView failed'}
Write-Output 'PASS original shortcut now resolves to the verified new program. No forced exits.'
