; CleanSweep installer (Inno Setup 6). Built by .github/workflows/build.yml or scripts\build_exe.bat:
;   ISCC.exe /DAppVersion=1.0.0 installer\cleansweep.iss   ->  dist\CleanSweep-Setup.exe
;
; Installs per-user (no admin prompt) to %LOCALAPPDATA%\Programs\CleanSweep, adds a Start menu shortcut
; (desktop shortcut optional), and registers an uninstaller in Windows Settings > Apps.
; The uninstaller removes CleanSweep's settings and error log. It never touches your photo folders
; or their _duplicates folders.

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{3C9E2B71-5A4D-4F0E-9B6C-8D21E7A4F530}
AppName=CleanSweep
AppVersion={#AppVersion}
AppVerName=CleanSweep {#AppVersion}
AppPublisher=CleanSweep
AppPublisherURL=https://github.com/allen1versonfr/cleansweep
AppSupportURL=https://github.com/allen1versonfr/cleansweep/issues
AppUpdatesURL=https://github.com/allen1versonfr/cleansweep/releases
VersionInfoVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\CleanSweep
DefaultGroupName=CleanSweep
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=CleanSweep-Setup
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\CleanSweep.exe
UninstallDisplayName=CleanSweep
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[InstallDelete]
; clear the previous version's libraries so an upgrade doesn't mix old and new files
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\CleanSweep\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\CleanSweep"; Filename: "{app}\CleanSweep.exe"
Name: "{autoprograms}\Uninstall CleanSweep"; Filename: "{uninstallexe}"
Name: "{autodesktop}\CleanSweep"; Filename: "{app}\CleanSweep.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\CleanSweep.exe"; Description: "Open CleanSweep"; Flags: nowait postinstall skipifsilent
; after an in-app update, reopen CleanSweep
Filename: "{app}\CleanSweep.exe"; Flags: nowait; Check: IsAppUpdate

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/f /im CleanSweep.exe"; Flags: runhidden; RunOnceId: "StopCleanSweep"

[UninstallDelete]
Type: filesandordirs; Name: "{app}"
; settings (last folder used) and error log
Type: filesandordirs; Name: "{localappdata}\CleanSweep"

[Code]
{ In-app updates run Setup as:  CleanSweep-Setup.exe /SILENT /SUPPRESSMSGBOXES /UPDATE=1
  It waits for CleanSweep to close itself, upgrades in place and opens CleanSweep again. }
function IsAppUpdate(): Boolean;
begin
  Result := ExpandConstant('{param:UPDATE|0}') = '1';
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  { started by CleanSweep itself, which is closing: give it a moment first }
  if IsAppUpdate() then
    Sleep(2500);
  { close a running CleanSweep before upgrading it }
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/f /im CleanSweep.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Sleep(500);
  Result := '';
end;
