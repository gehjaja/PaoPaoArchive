#define ArchiveName "泡泡档案馆"
#define ArchiveExe "PaoPaoArchive.exe"
#define GuideFile "使用教程.html"

[Setup]
#ifdef Verification
AppId=PaoPaoArchiveVerification
Uninstallable=no
CreateUninstallRegKey=no
#else
AppId={{0A59434D-A8A3-45D9-A34E-85D08F20D678}
#endif
AppName={#ArchiveName}
#ifdef CandidateLabel
AppVersion={#ReleaseVersion} {#CandidateLabel}
AppVerName={#ArchiveName} {#ReleaseVersion} {#CandidateLabel}
VersionInfoDescription={#ArchiveName} {#ReleaseVersion} {#CandidateLabel} 安装程序
#else
AppVersion={#ReleaseVersion}
VersionInfoDescription={#ArchiveName}安装程序
#endif
VersionInfoVersion={#ReleaseVersion}
VersionInfoProductName={#ArchiveName}
DefaultDirName={localappdata}\Programs\PaoPaoArchive
UsePreviousAppDir=yes
AppendDefaultDirName=no
PrivilegesRequired=lowest
MinVersion=10.0
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
DisableProgramGroupPage=yes
DisableWelcomePage=yes
DisableDirPage=auto
DisableReadyPage=no
DisableFinishedPage=yes
UninstallDisplayIcon={app}\{#ArchiveExe}
; An old copy may still be analysing a log in the tray. Never force it closed.
CloseApplications=no
RestartApplications=no
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Files]
; Only deploy program files. The application owns its data directory.
Source: "{#SourcePackage}\{#ArchiveExe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourcePackage}\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs
#ifdef BundledGuide
Source: "{#SourcePackage}\{#GuideFile}"; DestDir: "{app}"; Flags: ignoreversion
#else
Source: "..\frontend\quick-start.html"; DestDir: "{app}"; DestName: "{#GuideFile}"; Flags: ignoreversion
#endif
Source: "installed.flag"; DestDir: "{app}"; Flags: ignoreversion
Source: "installed.flag"; DestDir: "{app}"; DestName: "upgrade.pending"; Flags: ignoreversion; Check: IsUpdating

#ifdef Verification
[Icons]
Name: "{app}\{#ArchiveName}"; Filename: "{app}\{#ArchiveExe}"; WorkingDir: "{app}"
#else
[Registry]
; Keep the folder reference across uninstall and reinstall, even before the first launch.
Root: HKCU; Subkey: "Software\PaoPaoArchive"; ValueType: string; ValueName: "LegacyDirectory"; ValueData: "{code:LegacyArchiveDirectory}"; Flags: createvalueifdoesntexist; Check: HasLegacyArchive

[Icons]
Name: "{userdesktop}\{#ArchiveName}"; Filename: "{app}\{#ArchiveExe}"; WorkingDir: "{app}"
Name: "{userprograms}\{#ArchiveName}"; Filename: "{app}\{#ArchiveExe}"; WorkingDir: "{app}"
Name: "{userprograms}\{#ArchiveName} 使用教程"; Filename: "{app}\{#GuideFile}"

#endif
[Run]
#ifdef Verification
Filename: "{app}\{#ArchiveExe}"; Parameters: "--gui-smoke-test ""{app}\interactive.json"" --data-dir ""{app}\interactive-data"""; WorkingDir: "{app}"; Flags: nowait skipifsilent
#else
Filename: "{app}\{#ArchiveExe}"; WorkingDir: "{app}"; Flags: nowait skipifsilent
#endif

[Code]
var
  Updating: Boolean;
  ExitTimer: UINT_PTR;
  WaitTicks: Integer;

function ExistingInstallation: Boolean;
begin
  Result := FileExists(AddBackslash(WizardDirValue) + 'installed.flag') and
            FileExists(AddBackslash(WizardDirValue) + '{#ArchiveExe}');
end;

function IsUpdating: Boolean;
begin
  Result := Updating;
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID = wpSelectDir) and ExistingInstallation;
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo,
  MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
begin
  if ExistingInstallation then
    Result := '继续用原来的桌面快捷方式。' + NewLine + NewLine +
      '更新后会自动打开原档案。首次打开已有档案前，会在本机保存一份恢复点。' +
      NewLine + NewLine + '如果旧版仍在运行，安装程序会等你退出，不会强行结束任务。'
  else
    Result := '安装后会自动打开，并创建桌面快捷方式。' + NewLine + NewLine +
      '本机已有安装版档案时会继续使用。需要从便携版搬家时，打开后选择旧版文件夹即可。';
  Result := Result + NewLine + NewLine + MemoDirInfo;
end;

procedure CurPageChanged(PageID: Integer);
var
  Extra: Integer;
begin
  if PageID <> wpReady then exit;
  Extra := ScaleX(132) - WizardForm.NextButton.Width;
  if Extra > 0 then begin
    WizardForm.BackButton.Left := WizardForm.BackButton.Left - Extra;
    WizardForm.NextButton.Left := WizardForm.NextButton.Left - Extra;
    WizardForm.NextButton.Width := WizardForm.NextButton.Width + Extra;
  end;
  if ExistingInstallation then begin
    WizardForm.PageNameLabel.Caption := '更新泡泡档案馆';
    WizardForm.ReadyLabel.Caption := '保留本机的团次、调查员、图片和设置，不用手动搬文件。';
    WizardForm.NextButton.Caption := '保留档案并更新';
  end else begin
    WizardForm.PageNameLabel.Caption := '安装泡泡档案馆';
    WizardForm.ReadyLabel.Caption := '安装完成后，选一份骰娘日志就能开始。';
    WizardForm.NextButton.Caption := '安装并打开';
  end;
end;

function OpenExistingProgram(Name: String; Access, ShareMode, Security, Creation, Attributes, Template: LongWord): THandle;
  external 'CreateFileW@kernel32.dll stdcall';
function ReleaseProgram(Handle: THandle): Boolean;
  external 'CloseHandle@kernel32.dll stdcall';
function SetTimer(hWnd: HWND; nIDEvent: UINT_PTR; uElapse: UINT; lpTimerFunc: NativeInt): UINT_PTR;
  external 'SetTimer@user32.dll stdcall';
function KillTimer(hWnd: HWND; nIDEvent: UINT_PTR): BOOL;
  external 'KillTimer@user32.dll stdcall';

function ProgramAvailable(const ProgramFile: String; var LastError: Integer): Boolean;
var
  Handle: THandle;
begin
  LastError := 0;
  Result := True;
  if not FileExists(ProgramFile) then exit;
  { OPEN_EXISTING with write access checks the image lock without writing any bytes. }
  Handle := OpenExistingProgram(ProgramFile, $40000000, 7, 0, 3, 0, 0);
  if Handle = THandle(-1) then begin
    LastError := DLLGetLastError;
    Result := False;
  end else
    ReleaseProgram(Handle);
end;

procedure StopWatchingExit;
begin
  if ExitTimer <> 0 then KillTimer(0, ExitTimer);
  ExitTimer := 0;
end;

procedure CheckProgramExit(Window: HWND; Msg: UINT; Timer: UINT_PTR; Tick: DWORD);
var
  ErrorCode: Integer;
  Ready: Boolean;
begin
  if (ExitTimer = 0) or (Timer <> ExitTimer) or (WizardForm = nil) then exit;
  if WizardForm.CurPageID <> wpReady then begin
    StopWatchingExit;
    exit;
  end;
  if not WizardForm.Enabled then exit;
  Inc(WaitTicks);
  Ready := ProgramAvailable(AddBackslash(WizardDirValue) + '{#ArchiveExe}', ErrorCode);
  if not Ready and (WaitTicks < 300) then exit;
  StopWatchingExit;
  WizardForm.NextButton.Enabled := True;
  WizardForm.NextButton.Caption := '保留档案并更新';
  if Ready then begin
    Log('Old program released. Continuing the confirmed update.');
    WizardForm.ReadyLabel.Caption := '旧版已退出，正在继续更新。';
    PostMessage(WizardForm.NextButton.Handle, $00F5, 0, 0);
  end else begin
    WizardForm.ReadyLabel.Caption := '等待已暂停，尚未修改任何文件。';
    WizardForm.ReadyMemo.Text := '请退出旧版后再点「保留档案并更新」。' + #13#10 +
      '如果已经退出，请检查程序文件有没有被占用，以及安装目录是否可写。';
  end;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  ErrorCode: Integer;
begin
  Result := True;
  if WizardSilent or (CurPageID <> wpReady) or not ExistingInstallation then exit;
  if ExitTimer <> 0 then begin
    Result := False;
    exit;
  end;
  if ProgramAvailable(AddBackslash(WizardDirValue) + '{#ArchiveExe}', ErrorCode) then exit;
  WaitTicks := 0;
  ExitTimer := SetTimer(0, 0, 500, CreateCallback(@CheckProgramExit));
  if ExitTimer = 0 then exit;
  Log('Waiting for program file in interactive update, Windows error ' + IntToStr(ErrorCode));
  WizardForm.ReadyLabel.Caption := '请退出旧版，安装程序会自动继续。';
  WizardForm.ReadyMemo.Text := '1. 保存编辑，等正在进行的任务结束。' + #13#10#13#10 +
    '2. 右键点击屏幕右下角的泡泡档案馆图标，选择「退出泡泡档案馆」。图标也可能藏在小箭头里。' + #13#10#13#10 +
    '只关窗口会收进托盘。想稍后再更新，可以点「取消」。';
  WizardForm.NextButton.Caption := '等待旧版退出';
  WizardForm.NextButton.Enabled := False;
  Result := False;
end;

procedure CancelButtonClick(CurPageID: Integer; var Cancel, Confirm: Boolean);
begin
  if ExitTimer <> 0 then begin
    StopWatchingExit;
    Confirm := False;
    Cancel := True;
    Log('Update wait cancelled before replacement.');
  end;
end;

procedure DeinitializeSetup;
begin
  StopWatchingExit;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ProgramFile: String;
  Attempt, LastError: Integer;
begin
  Result := '';
  Updating := ExistingInstallation;
  ProgramFile := ExpandConstant('{app}\{#ArchiveExe}');
  for Attempt := 1 to 16 do begin
    if ProgramAvailable(ProgramFile, LastError) then exit;
    if Attempt = 1 then Log('Waiting for program file, Windows error ' + IntToStr(LastError));
    if Attempt < 16 then Sleep(200);
  end;
  Log('Program unavailable, Windows error ' + IntToStr(LastError));
  Result := '旧版仍在运行，或程序文件正被占用。尚未更改程序和档案。' + #13#10#13#10 +
    '请先保存编辑并等任务完成。右键点击屏幕右下角的泡泡档案馆图标，选择「退出泡泡档案馆」，再点重试。' + #13#10#13#10 +
    '只关窗口会收进托盘。若已退出，请检查安装目录是否可写。';
end;

function ContainsArchive(const Directory: String): Boolean;
begin
  Result := FileExists(AddBackslash(Directory) + 'archive.sqlite3') or
    FileExists(AddBackslash(Directory) + 'settings.json');
end;

function LegacyArchiveDirectory(Param: String): String;
var
  Previous, Selected: String;
begin
  Result := '';
  Previous := WizardForm.PrevAppDir;
  if Previous <> '' then begin
    Previous := AddBackslash(Previous) + 'data';
    if ContainsArchive(Previous) then begin
      Result := Previous;
      exit;
    end;
  end;
  Selected := ExpandConstant('{app}\data');
  if ContainsArchive(Selected) then
    Result := Selected;
end;

function HasLegacyArchive: Boolean;
begin
  Result := LegacyArchiveDirectory('') <> '';
end;
