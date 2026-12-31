; Compile after Build-EXE.bat with Inno Setup 6.3+ or 7.
#define AppName "Zapret Desk"
#define AppVersion "1.6.4"
#define AppExe "ZapretDesk.exe"

[Setup]
; Keep this ID unchanged in future versions so installation upgrades in place.
AppId={{79B362A1-A00A-480F-994F-DC59C7A69136}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Zapret Desk
DefaultDirName={autopf}\Zapret Desk
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0
OutputDir=installer-output
OutputBaseFilename=ZapretDesk-Setup-{#AppVersion}-x64
SetupIconFile=assets\app.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
AppMutex=Local\ZapretDesk.Desktop
RestartApplications=no
VersionInfoVersion={#AppVersion}

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; A running helper must not be overwritten on upgrade or rollback.
Source: "dist\ZapretDesk\DeskUpdate.exe"; DestDir: "{app}"; DestName: "DeskUpdate-{#AppVersion}.exe"; Flags: onlyifdoesntexist
Source: "dist\ZapretDesk\*"; Excludes: "DeskUpdate.exe"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "TELEGRAM.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "PRIVACY.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "THIRD-PARTY-NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
Type: files; Name: "{app}\VPN.md"
Type: files; Name: "{app}\XRAY.md"

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; AppUserModelID: "ZapretDesk.Desktop"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon; AppUserModelID: "ZapretDesk.Desktop"

; No automatic application launch: the recipient starts it from their shortcut.
; Do not delete LocalAppData: it contains user lists, backups and settings.
[UninstallRun]
Filename: "{app}\{#AppExe}"; Parameters: "--remove-startup"; Flags: waituntilterminated skipifdoesntexist; RunOnceId: "RemoveCurrentUserStartup"

[Code]
function InitializeUninstall(): Boolean;
begin
  if UninstallSilent then
    Result := True
  else
    Result := MsgBox('Перед удалением закройте Zapret Desk через меню значка в трее: «Выход и остановка обхода».' + #13#10 + #13#10 +
      'Настройки, набор zapret и резервные копии сохранятся. Продолжить?',
      mbConfirmation, MB_YESNO) = IDYES;
end;
