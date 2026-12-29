# Compile a private verification installer. It writes shortcuts only inside
# a new test directory and launches a WebView smoke test on isolated data.
param([Parameter(Mandatory)][string]$Package)
$ErrorActionPreference='Stop'
$desktop=Split-Path -Parent $PSScriptRoot
$compiler=Join-Path $desktop '.build/install-tools/inno-7.1.1/ISCC.exe'
$folder=Join-Path $desktop ('.build/wizard-'+[guid]::NewGuid().ToString('N'))
$target=Join-Path $folder 'app'
$program=Join-Path $target 'PaoPaoArchive.exe'
$marker=Join-Path $target 'upgrade.pending'
$report=Join-Path $target 'interactive.json'
New-Item -ItemType Directory -Path $folder | Out-Null
$source=Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $desktop 'installer.iss')
if(!$source.Contains('AppId=PaoPaoArchiveVerification') -or !$source.Contains('--gui-smoke-test')){throw 'Missing verification mode'}
# Log the real button caption and click the wizard button from inside this
# verification build. These callbacks are never compiled into a normal setup.
$hooks=@'
  if PageID = wpSelectDir then begin
    Log('TEST choose directory');
    PostMessage(WizardForm.NextButton.Handle, $00F5, 0, 0);
  end;
'@
$click=@'
  Log('TEST action ' + WizardForm.NextButton.Caption);
  Log('TEST memo ' + WizardForm.ReadyMemo.Text);
  PostMessage(WizardForm.NextButton.Handle, $00F5, 0, 0);
'@
$source=$source.Replace('  if PageID <> wpReady then exit;', $hooks + [Environment]::NewLine + '  if PageID <> wpReady then exit;')
$cancelHook=@'
  WizardForm.NextButton.Caption := '等待旧版退出';
  if ExpandConstant('{param:canceltest|no}') = 'yes' then
    PostMessage(WizardForm.CancelButton.Handle, $00F5, 0, 0);
'@
$source=$source.Replace("  WizardForm.NextButton.Caption := '等待旧版退出';",$cancelHook)
$pos=$source.IndexOf('end;', $source.IndexOf("WizardForm.NextButton.Caption := '安装并打开'"))
$pos=$source.IndexOf('end;', $pos + 4)
if ($pos -lt 0 -or !$source.Contains("Log('TEST choose directory')")) {throw 'Missing installer wizard hooks'}
$source=$source.Insert($pos,$click + [Environment]::NewLine)
$script=Join-Path $folder 'test.iss'
[IO.File]::WriteAllText($script,$source,[Text.UTF8Encoding]::new($true))
Copy-Item -LiteralPath (Join-Path $desktop 'installed.flag') -Destination $folder
& $compiler /Q /DVerification /DBundledGuide /DReleaseVersion=1.4.0 "/DSourcePackage=$Package" "/O$folder" /Fwizard $script
if($LASTEXITCODE){throw 'Verification installer did not compile'}
$env:YOG_ARCHIVE_DATA=Join-Path $folder 'private'
function Invoke-ArchiveWizardTest([string]$Case,[switch]$Silent,[IO.FileStream]$TemporaryLock) {
    $log=Join-Path $folder "$Case.log"
    $arguments=@('/SP-','/NORESTART',('/DIR="{0}"' -f $target),('/LOG="{0}"' -f $log))
    if ($Silent) {$arguments+=@('/VERYSILENT','/SUPPRESSMSGBOXES')}
    if ($Case -eq 'cancel') {$arguments+='/canceltest=yes'}
    $process=Start-Process -FilePath (Join-Path $folder 'wizard.exe') -ArgumentList $arguments -WindowStyle Hidden -PassThru
    if($TemporaryLock) {
        $unlockBy=[datetime]::UtcNow.AddSeconds(12)
        while (!$process.HasExited -and [datetime]::UtcNow -lt $unlockBy) {
            if ((Test-Path -LiteralPath $log) -and (Select-String -LiteralPath $log -Quiet -SimpleMatch 'Waiting for program file')) {break}
            Start-Sleep -Milliseconds 60
        }
        $TemporaryLock.Dispose()
    }
    if(!$process.WaitForExit(60000)){throw "Wizard timed out on $Case at $folder"}
    $journal=Get-Content -Raw -Encoding UTF8 -LiteralPath $log
    if ($Case -eq 'cancel') {
        if ($process.ExitCode -eq 0 -or (Test-Path -LiteralPath $marker) -or !$journal.Contains('Update wait cancelled')) {
            throw "Cancellation failed at $folder"
        }
        Write-Output 'Interactive waiting cancelled safely, no installation or marker.'
        return
    }
    if ($Case -eq 'locked') {
        if ($process.ExitCode -eq 0 -or (Test-Path -LiteralPath $marker) -or !$journal.Contains('旧版仍在运行')) {
            throw "Locked update not rejected in $folder ($($process.ExitCode))"
        }
        Write-Output 'Locked application detected before installation. No marker written.'
        return
    }
    if ($process.ExitCode -ne 0) {throw "Failed $Case ($($process.ExitCode)) at $folder"}
    if ($Case -eq 'fresh') {
        if(!$journal.Contains('TEST action 安装并打开') -or (Test-Path -LiteralPath $marker)){throw "Fresh wizard mismatch at $folder"}
    } else {
        if(!$journal.Contains('TEST action 保留档案并更新') -or $journal.Contains('TEST choose directory') -or
           !$journal.Contains('恢复点') -or !(Test-Path -LiteralPath $marker)){throw "Upgrade wizard mismatch at $folder"}
        if ($TemporaryLock -and !$journal.Contains('Waiting for program file')){throw 'Transient file lock not reproduced'}
        if (!$journal.Contains('Continuing the confirmed update')) {throw 'No automatic continuation'}
        Write-Output 'Interactive update continued without a second click.'
    }
    $deadline=[datetime]::UtcNow.AddSeconds(40)
    while(!(Test-Path -LiteralPath $report) -and [datetime]::UtcNow -lt $deadline) {Start-Sleep -Milliseconds 150}
    if(!(Test-Path -LiteralPath $report)){throw "No auto-launch for $Case at $folder"}
    $result=Get-Content -LiteralPath $report -Raw -Encoding UTF8 | ConvertFrom-Json
    if(!$result.ok -or !$result.webview2 -or !$result.tray -or $result.data_dir -ne (Join-Path $target 'interactive-data')) {
        throw "Auto-launch mismatch at $folder"
    }
    Move-Item -LiteralPath $report -Destination (Join-Path $folder "$Case.json")
    Start-Sleep -Milliseconds 750
    Write-Output "$Case passed. $([regex]::Match($journal,'TEST action [^\r\n]+').Value), auto-launch, WebView2 and tray OK."
}
Write-Output $folder
Invoke-ArchiveWizardTest fresh
$before=(Get-FileHash -LiteralPath $program).Hash
$held=[IO.File]::Open($program,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
try {
    Invoke-ArchiveWizardTest locked -Silent
    Invoke-ArchiveWizardTest cancel
    if ((Get-FileHash -LiteralPath $program).Hash -ne $before) {throw 'Locked program changed'}
} finally {$held.Dispose()}
$closing=[IO.File]::Open($program,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
try {Invoke-ArchiveWizardTest updated -TemporaryLock $closing} finally {$closing.Dispose()}
if((Get-FileHash -LiteralPath $marker).Hash -ne (Get-FileHash -LiteralPath "$target/installed.flag").Hash){throw 'Wrong upgrade marker'}
Write-Output 'The separate smoke-test library left the real first-run marker intact.'
