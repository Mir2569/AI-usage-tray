#ifndef ProductKey
#define ProductKey "AIUsageTray"
#endif
#define ExeName "AIUsageTray.exe"
[Setup]
AppId={#ProductKey}
AppName=AI Usage Tray
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\AI Usage Tray
DisableDirPage=no
DisableProgramGroupPage=yes
DisableWelcomePage=no
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
MinVersion=10.0
AppMutex={#ProductKey}.SingleInstance
RestartApplications=no
OutputBaseFilename=AIUsageTray-Setup
SetupIconFile={#Payload}\app.ico
UninstallDisplayIcon={app}\{#ExeName}
LicenseFile={#Payload}\LICENSE
WizardStyle=modern
ShowLanguageDialog=yes
Compression=lzma2
SolidCompression=yes

[Languages]
Name: "ja"; MessagesFile: "compiler:Languages\Japanese.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
ja.Menu=スタートメニューに追加する
en.Menu=Add to the Start menu
ja.Desktop=デスクトップにショートカットを作成する
en.Desktop=Create a desktop shortcut
ja.Login=Windowsログイン時に自動起動する
en.Login=Start at Windows sign-in
ja.Launch=AI Usage Tray を起動する
en.Launch=Launch AI Usage Tray
ja.DeleteData=ポータブル版も使用する共有設定を削除しますか？ 残す場合は「いいえ」を選んでください。
en.DeleteData=Delete settings shared with the portable version? Choose No to keep them.
ja.Keep=共有設定を削除できませんでした。
en.Keep=Could not delete shared settings.

ja.ImportFailed=旧設定をコピーできませんでした。旧フォルダーの設定は残っています。
en.ImportFailed=Could not import the old settings. The original file is intact.
ja.LinkFailed=旧自動起動の登録を退避できませんでした。スタートアップを確認してください。
en.LinkFailed=Could not back up the old startup shortcut. Check your Startup folder.

[Tasks]
Name: "menu"; Description: "{cm:Menu}"
Name: "desktop"; Description: "{cm:Desktop}"; Flags: unchecked
Name: "startup"; Description: "{cm:Login}"; Flags: unchecked

[Files]
Source: "{#Payload}\*"; DestDir: "{app}"; Excludes: "config.json"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{userprograms}\AI Usage Tray"; Filename: "{app}\{#ExeName}"; Tasks: menu
Name: "{userdesktop}\AI Usage Tray"; Filename: "{app}\{#ExeName}"; Tasks: desktop

[InstallDelete]
Type: files; Name: "{userprograms}\AI Usage Tray.lnk"; Tasks: not menu; Check: OwnMenu
Type: files; Name: "{userdesktop}\AI Usage Tray.lnk"; Tasks: not desktop; Check: OwnDesktop

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "{#ProductKey}"; ValueData: """{app}\{#ExeName}"""; Tasks: startup
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "{#ProductKey}"; Flags: deletevalue; Tasks: not startup; Check: OwnRun

[Run]
Filename: "{app}\{#ExeName}"; Description: "{cm:Launch}"; Flags: nowait postinstall skipifsilent

[Code]
const RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';

var
  OptionsLoaded: Boolean;
  LastDir: String;

function OwnRun: Boolean;
var Cmd: String;
begin
  Result := RegQueryStringValue(HKCU, RunKey, '{#ProductKey}', Cmd) and
    (CompareText(Cmd, ExpandConstant('"{app}\{#ExeName}"')) = 0);
end;

function OwnLink(Path: String): Boolean;
var Shell, Link: Variant;
begin
  Result := False;
  if not FileExists(Path) then exit;
  try
    Shell := CreateOleObject('WScript.Shell');
    Link := Shell.CreateShortcut(Path);
    Result := CompareText(Link.TargetPath, ExpandConstant('{app}\{#ExeName}')) = 0;
  except
    Result := False;
  end;
end;

function OwnMenu: Boolean;
begin
  Result := OwnLink(ExpandConstant('{userprograms}\AI Usage Tray.lnk'));
end;

function OwnDesktop: Boolean;
begin
  Result := OwnLink(ExpandConstant('{userdesktop}\AI Usage Tray.lnk'));
end;


function LegacyShortcut: String;
begin
  Result := ExpandConstant('{userstartup}\{#ProductKey}.lnk');
end;

function LegacyExe: String;
var Shell, Link: Variant;
    Target: String;
begin
  Result := '';
  if not FileExists(LegacyShortcut) then exit;
  try
    Shell := CreateOleObject('WScript.Shell');
    Link := Shell.CreateShortcut(LegacyShortcut);
    Target := Link.TargetPath;
    if (CompareText(ExtractFileName(Target), '{#ExeName}') = 0) and
       (Link.Arguments = '') and FileExists(Target) then Result := Target;
  except
    Result := '';
  end;
end;

procedure CurStepChanged(Step: TSetupStep);
var OldExe, Source, Dest: String;
begin
  if Step <> ssPostInstall then exit;
  OldExe := LegacyExe;
  if OldExe = '' then exit;
  Source := ExtractFilePath(OldExe) + 'config.json';
  Dest := ExpandConstant('{userappdata}\{#ProductKey}\config.json');
  if FileExists(Source) and not FileExists(Dest) then begin
    ForceDirectories(ExtractFileDir(Dest));
    if not FileCopy(Source, Dest, True) then
      RaiseException(CustomMessage('ImportFailed'));
  end;
  ForceDirectories(ExtractFileDir(Dest));
  if not RenameFile(LegacyShortcut, ExtractFilePath(Dest) + 'startup.lnk.' +
    GetDateTimeString('yyyymmddhhnnss', '-', '-') + '.bak') then
    RaiseException(CustomMessage('LinkFailed'));
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = wpSelectTasks) and (not WizardSilent) and
     ((not OptionsLoaded) or (LastDir <> WizardDirValue)) then begin
    LastDir := WizardDirValue;
    OptionsLoaded := True;
    if OwnRun or (LegacyExe <> '') then WizardSelectTasks('startup')
    else WizardSelectTasks('!startup');
  end;
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
var Config: String;
begin
  if Step <> usUninstall then exit;
  if OwnRun then RegDeleteValue(HKCU, RunKey, '{#ProductKey}');
  Config := ExpandConstant('{userappdata}\{#ProductKey}\config.json');
  if FileExists(Config) and (not UninstallSilent) then
    if MsgBox(CustomMessage('DeleteData'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then begin
      if not DeleteFile(Config) then MsgBox(CustomMessage('Keep'), mbError, MB_OK);
      RemoveDir(ExtractFileDir(Config));
    end;
end;
