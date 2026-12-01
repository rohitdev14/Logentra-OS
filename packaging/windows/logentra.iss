#ifndef AppVersion
  #error Pass /DAppVersion= followed by APP_VERSION.
#endif

[Setup]
; never change: upgrades depend on it
AppId={{C2FC06C8-BFCF-4319-A1E4-4312B07933E6}
AppName=Logentra OS
AppVersion={#AppVersion}
AppPublisher=Rohit Khurana
AppPublisherURL=https://github.com/rohitdev14/Logentra-OS
DefaultDirName={localappdata}\Programs\Logentra
DefaultGroupName=Logentra OS
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\dist\installer
OutputBaseFilename=Logentra-OS-Setup-x64
SetupIconFile=..\..\ui\static\favicon.ico
UninstallDisplayIcon={app}\Logentra.exe
AppMutex=LogentraOS.Desktop
CloseApplications=yes
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\..\dist\Logentra\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Logentra OS"; Filename: "{app}\Logentra.exe"
Name: "{group}\Logentra OS demo (fictional data)"; Filename: "{app}\Logentra.exe"; Parameters: "--demo"
Name: "{autodesktop}\Logentra OS"; Filename: "{app}\Logentra.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Logentra.exe"; Description: "Launch Logentra OS"; Flags: postinstall nowait skipifsilent

[Code]
function SameOrUnder(Child, Parent: String): Boolean;
begin
  Parent := AddBackslash(ExpandFileName(Parent));
  Child := AddBackslash(ExpandFileName(Child));
  Result := CompareText(Copy(Child, 1, Length(Parent)), Parent) = 0;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  AppPath, DataPath: String;
begin
  AppPath := ExpandConstant('{app}');
  DataPath := ExpandConstant('{localappdata}\Logentra');
  Result := '';
  if SameOrUnder(AppPath, DataPath) or SameOrUnder(DataPath, AppPath) then
    Result := 'Choose an install folder separate from your Logentra data: ' + DataPath;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpFinished then
    WizardForm.FinishedLabel.Caption := WizardForm.FinishedLabel.Caption + #13#10#13#10 +
      'Your data is stored in ' + ExpandConstant('{localappdata}\Logentra') + '.' + #13#10 +
      'To stop Logentra, press Ctrl+C or close its console window.';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataPath: String;
begin
  if (CurUninstallStep <> usPostUninstall) or UninstallSilent then
    Exit;
  DataPath := ExpandConstant('{localappdata}\Logentra');
  if DirExists(DataPath) then
    if MsgBox('Also delete your Logentra data (database and attachments) in ' +
      DataPath + '? This cannot be undone.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      if not DelTree(DataPath, True, True, True) then
        MsgBox('Could not delete all Logentra data in ' + DataPath + '.', mbError, MB_OK);
end;
