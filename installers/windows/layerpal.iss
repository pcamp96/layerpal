; LayerPal Windows Installer — Inno Setup script
;
; Builds a self-contained installer that lays down:
;   - embedded Python 3.13 + pre-installed venv
;   - backend source + pre-built frontend bundle
;   - NSSM + ffmpeg under bin/
;   - a Windows service running as LocalSystem
;
; It also moves people over from Bambuddy: when it finds a Bambuddy install
; or Bambuddy data on the machine, it offers to copy (or move) that data into
; LayerPal and turns the Bambuddy service off, since both listen on port 8000.
; See "Moving from Bambuddy" in installers/windows/README.md.
;
; Build prerequisites: run installers/windows/build.py first to stage
; the build/staging/ tree, then compile this file with ISCC.exe.
;
; See installers/windows/README.md for the full pipeline.

#define MyAppName "LayerPal"
#define MyAppPublisher "Campanale LLC"
#define MyAppURL "https://github.com/pcamp96/layerpal"
#define ServiceName "LayerPal"
#define DefaultPort "8000"

; What a Bambuddy install from upstream's installer looks like on disk.
#define BambuddyService "Bambuddy"
#define BambuddyDataRoot "{commonappdata}\Bambuddy"

; Version is stamped by build.py into build\staging\version.iss as a
; #define directive. Falls back to a placeholder if you ran ISCC without
; running build.py first (don't ship that build).
#ifexist "build\staging\version.iss"
  #include "build\staging\version.iss"
#else
  #define MyAppVersion "0.0.0+dev"
#endif

[Setup]
; LayerPal's own AppId. It must never match Bambuddy's
; ({8C9C9E1A-7C5A-4F2A-9F1B-BAMBUDDY00001}), or Windows would treat one app as
; an upgrade of the other.
AppId={{F5B1A229-2FF5-4623-B7D4-E8AAF901E697}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName={autopf}\LayerPal
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
LicenseFile=..\..\LICENSE
OutputDir=build\output
OutputBaseFilename=layerpal-{#MyAppVersion}-windows-x64-setup
Compression=lzma
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Admin required: we register a Windows service and write to ProgramData
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=
; layerpal.ico is a multi-resolution .ico (16-256) generated from
; frontend/public/img/favicon.png; it lives next to this .iss so the
; SourcePath-relative reference works during compile, and the [Files] entry
; stages it into {app} for Add/Remove Programs.
SetupIconFile=layerpal.ico
UninstallDisplayIcon={app}\layerpal.ico
VersionInfoCompany={#MyAppPublisher}
VersionInfoProductName={#MyAppName}
VersionInfoDescription={#MyAppName} Setup
DisableDirPage=no
DisableReadyPage=no
ChangesEnvironment=no
CloseApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "german"; MessagesFile: "compiler:Languages\German.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked
Name: "firewallrule"; Description: "Add Windows Firewall rule for LayerPal (port {#DefaultPort})"; GroupDescription: "Network:"

[Files]
; NSSM again, unpacked to {tmp} only: the Bambuddy hand-over in
; PrepareToInstall needs it before the real copy below is installed.
Source: "build\staging\bin\nssm.exe"; Flags: dontcopy
; Embedded Python (entire tree)
Source: "build\staging\python\*"; DestDir: "{app}\python"; Flags: recursesubdirs ignoreversion
; Backend + frontend
Source: "build\staging\app\*"; DestDir: "{app}\app"; Flags: recursesubdirs ignoreversion
; NSSM, ffmpeg, ffprobe
Source: "build\staging\bin\*"; DestDir: "{app}\bin"; Flags: recursesubdirs ignoreversion
; Service install/uninstall scripts
Source: "build\staging\service\*"; DestDir: "{app}\service"; Flags: recursesubdirs ignoreversion
; Version stamp
Source: "build\staging\VERSION"; DestDir: "{app}"; Flags: ignoreversion
; App icon — used by UninstallDisplayIcon (Add/Remove Programs) and the
; Start Menu / desktop shortcuts. Lives at the install root so the
; UninstallDisplayIcon path stays stable when the [Files] tree changes.
Source: "layerpal.ico"; DestDir: "{app}"; Flags: ignoreversion

[Dirs]
; ProgramData layout — created with permissions LocalSystem can write to
Name: "{commonappdata}\LayerPal"; Permissions: users-modify
Name: "{commonappdata}\LayerPal\data"; Permissions: users-modify
Name: "{commonappdata}\LayerPal\logs"; Permissions: users-modify

[Icons]
Name: "{group}\Open LayerPal Dashboard"; Filename: "http://localhost:{#DefaultPort}"; IconFilename: "{app}\layerpal.ico"
Name: "{group}\LayerPal Logs"; Filename: "{commonappdata}\LayerPal\logs"
Name: "{group}\Uninstall LayerPal"; Filename: "{uninstallexe}"
Name: "{commondesktop}\LayerPal"; Filename: "http://localhost:{#DefaultPort}"; IconFilename: "{app}\layerpal.ico"; Tasks: desktopicon

[Run]
; Register and start the Windows service
Filename: "{app}\service\install-service.bat"; Parameters: """{app}"" ""{commonappdata}\LayerPal"" {#DefaultPort}"; Flags: runhidden waituntilterminated; StatusMsg: "Registering LayerPal service..."

; Open Windows Firewall on the dashboard port. We do this only if the
; user opted in via the firewallrule task — some environments manage
; firewall centrally and prefer to handle this themselves.
Filename: "netsh.exe"; Parameters: "advfirewall firewall add rule name=""LayerPal Dashboard"" dir=in action=allow protocol=TCP localport={#DefaultPort}"; Flags: runhidden waituntilterminated; Tasks: firewallrule; StatusMsg: "Adding firewall rule..."

; Open the dashboard in the user's default browser at the end of install
Filename: "http://localhost:{#DefaultPort}"; Flags: shellexec postinstall nowait skipifsilent; Description: "Open LayerPal Dashboard"

[UninstallRun]
; Stop + deregister the service before file removal. RunOnceId makes the
; entry run-once per uninstall pass (Inno Setup default is to re-run on
; every pass, which can fire multiple times during upgrade flows).
Filename: "{app}\service\uninstall-service.bat"; Parameters: """{app}"""; Flags: runhidden waituntilterminated; RunOnceId: "StopLayerPalService"

; Remove the firewall rule (silently — if it doesn't exist, netsh just complains)
Filename: "netsh.exe"; Parameters: "advfirewall firewall delete rule name=""LayerPal Dashboard"""; Flags: runhidden waituntilterminated; RunOnceId: "RemoveFirewallRule"

[UninstallDelete]
; Remove install dir contents; leave ProgramData\LayerPal alone so the
; user keeps their database + archives. Re-installing on top picks them
; back up automatically.
Type: filesandordirs; Name: "{app}"

[Code]

// ---------------------------------------------------------------------------
// Moving from Bambuddy
//
// LayerPal is a fork of Bambuddy and reads Bambuddy's data folder as is: the
// database keeps the name bambuddy.db, and LayerPal's migrations bring an
// older Bambuddy schema up to date on first start. So importing is a folder
// copy from ProgramData\Bambuddy\data to ProgramData\LayerPal\data, done in
// PrepareToInstall before LayerPal's service first starts.
//
// The import is offered only when LayerPal has no database yet, so an upgrade
// or a reinstall never overwrites LayerPal data with Bambuddy's.
//
// Silent installs take /BAMBUDDY=copy (the default), /BAMBUDDY=move or
// /BAMBUDDY=skip.
// ---------------------------------------------------------------------------

const
  ImportCopy = 0;
  ImportMove = 1;
  ImportSkip = 2;

var
  ImportPage: TInputOptionWizardPage;
  BambuddyDataFound: Boolean;
  BambuddyServiceFound: Boolean;

function BambuddyDataDir(): String;
begin
  Result := ExpandConstant('{#BambuddyDataRoot}\data');
end;

function LayerPalDataDir(): String;
begin
  Result := ExpandConstant('{commonappdata}\LayerPal\data');
end;

// bambutrack.db is the name Bambuddy used before it was renamed; Bambuddy
// (and LayerPal) still rename it on first start.
function HasDatabase(Dir: String): Boolean;
begin
  Result := FileExists(Dir + '\bambuddy.db') or FileExists(Dir + '\bambutrack.db');
end;

function ServiceExists(Name: String): Boolean;
begin
  Result := RegKeyExists(HKLM, 'SYSTEM\CurrentControlSet\Services\' + Name);
end;

function ImportChoice(): Integer;
var
  Param: String;
begin
  Result := ImportSkip;
  if not BambuddyDataFound then
    exit;
  if WizardSilent() then
  begin
    Param := Lowercase(ExpandConstant('{param:BAMBUDDY|copy}'));
    if Param = 'move' then
      Result := ImportMove
    else if Param = 'skip' then
      Result := ImportSkip
    else
      Result := ImportCopy;
  end
  else
    Result := ImportPage.SelectedValueIndex;
end;

procedure InitializeWizard();
begin
  BambuddyServiceFound := ServiceExists('{#BambuddyService}');
  BambuddyDataFound := HasDatabase(BambuddyDataDir()) and not HasDatabase(LayerPalDataDir());

  ImportPage := CreateInputOptionPage(wpSelectTasks,
    'Moving from Bambuddy',
    'Bring your Bambuddy printers, print archive and settings into LayerPal.',
    'Setup found Bambuddy data in ' + BambuddyDataDir() + '.' + #13#10#13#10 +
    'LayerPal is built on Bambuddy and uses the same data. Your logins, ' +
    'printers, archive, spools and settings come across as they are.' + #13#10#13#10 +
    'Bambuddy and LayerPal both use port {#DefaultPort}, so Setup turns off ' +
    'the Bambuddy service. Bambuddy stays installed; you can uninstall it ' +
    'from Settings > Apps once LayerPal is running.',
    True, False);
  ImportPage.Add('Copy my Bambuddy data (Bambuddy keeps its copy; needs disk space for a second copy of the archive)');
  ImportPage.Add('Move my Bambuddy data (no extra disk space; Bambuddy is left with no data)');
  ImportPage.Add('Don''t import; start LayerPal empty');
  ImportPage.SelectedValueIndex := ImportCopy;
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID = ImportPage.ID) and not BambuddyDataFound;
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo,
  MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
var
  Bambuddy: String;
begin
  Result := MemoDirInfo;
  if MemoGroupInfo <> '' then
    Result := Result + NewLine + NewLine + MemoGroupInfo;
  if MemoTasksInfo <> '' then
    Result := Result + NewLine + NewLine + MemoTasksInfo;

  Bambuddy := '';
  if BambuddyServiceFound then
    Bambuddy := Bambuddy + NewLine + Space + 'Stop the Bambuddy service and set it to not start with Windows';
  case ImportChoice() of
    ImportCopy: Bambuddy := Bambuddy + NewLine + Space + 'Copy Bambuddy data into ' + LayerPalDataDir();
    ImportMove: Bambuddy := Bambuddy + NewLine + Space + 'Move Bambuddy data into ' + LayerPalDataDir();
  end;
  if Bambuddy <> '' then
    Result := Result + NewLine + NewLine + 'Bambuddy:' + Bambuddy;
end;

function RunNssm(Nssm, Params: String): Integer;
begin
  if not Exec(Nssm, Params, '', SW_HIDE, ewWaitUntilTerminated, Result) then
    Result := -1;
  Log(Format('nssm %s -> %d', [Params, Result]));
end;

// Turn the Bambuddy service off so it frees port 8000 and stops writing to
// its database while the import copies it. NSSM's stop and set commands work
// on any Windows service, so this uses LayerPal's own copy rather than
// looking for Bambuddy's.
procedure StopBambuddy(Nssm: String);
begin
  RunNssm(Nssm, 'stop {#BambuddyService}');
  RunNssm(Nssm, 'set {#BambuddyService} Start SERVICE_DISABLED');
  // Same pause as the LayerPal stop below: let python.exe finish exiting so
  // SQLite's WAL is checkpointed before anything copies the database.
  Sleep(1500);
end;

// Undo StopBambuddy when the import fails, so a failed install doesn't leave
// the user with neither app running.
procedure RestoreBambuddy(Nssm: String);
begin
  RunNssm(Nssm, 'set {#BambuddyService} Start SERVICE_AUTO_START');
  RunNssm(Nssm, 'start {#BambuddyService}');
end;

function CopyBambuddyData(): String;
var
  ResultCode: Integer;
  LogFile: String;
begin
  Result := '';
  // Not {tmp}: Setup deletes that when it exits, and the log matters most
  // after a failed copy.
  ForceDirectories(ExpandConstant('{commonappdata}\LayerPal\logs'));
  LogFile := ExpandConstant('{commonappdata}\LayerPal\logs\bambuddy-import.log');
  // /E copies the whole tree, empty folders included. Robocopy exit codes
  // below 8 all mean success (they report what was or wasn't copied).
  if not Exec(ExpandConstant('{sys}\robocopy.exe'),
      '"' + BambuddyDataDir() + '" "' + LayerPalDataDir() + '" /E /R:2 /W:2 /NP /LOG:"' + LogFile + '"',
      '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    Result := 'Could not run robocopy to copy your Bambuddy data.'
  else if ResultCode >= 8 then
  begin
    Result := Format('Copying your Bambuddy data failed (robocopy exit code %d). ' +
      'Nothing was changed in %s. The copy log is %s.', [ResultCode, BambuddyDataDir(), LogFile]);
    // Remove the partial copy. A half-copied bambuddy.db would otherwise
    // make the next Setup run think LayerPal already has data and skip the
    // import. The import only runs when LayerPal had no database, so this
    // folder holds nothing but what robocopy just wrote.
    DelTree(LayerPalDataDir(), True, True, True);
  end;
  Log(Format('robocopy -> %d', [ResultCode]));
end;

function MoveBambuddyData(): String;
var
  Target: String;
begin
  Result := '';
  Target := LayerPalDataDir();
  // A previous LayerPal install can leave an empty data folder behind;
  // RenameFile needs the target name free. RemoveDir only removes it if it
  // is empty, and HasDatabase() already ruled out a LayerPal database.
  if DirExists(Target) then
    RemoveDir(Target);
  if DirExists(Target) then
    Result := 'Setup could not move your Bambuddy data because ' + Target +
      ' already holds files. Choose Copy instead, or empty that folder first.'
  else
  begin
    ForceDirectories(ExtractFileDir(Target));
    if not RenameFile(BambuddyDataDir(), Target) then
      Result := 'Setup could not move ' + BambuddyDataDir() + ' to ' + Target +
        '. A program may still have files open in it. Choose Copy instead, or close that program and run Setup again.';
  end;
end;

// Stop the services BEFORE the [Files] section copies anything, so file
// locks on python.exe / .pyd / nssm.exe release in time for the overwrite.
// Without this, upgrading over a running install fails with "permission
// denied" on every file the service has open.
//
// On a fresh install {app}\bin\nssm.exe doesn't exist yet — FileExists
// guards that path so the stop is a no-op for first-time installers. The
// Sleep gives Windows a beat to finalize the python.exe unload before the
// [Files] step starts grabbing exclusive handles.
//
// The install-service.bat in [Run] does `nssm remove ... confirm` plus a
// fresh `nssm install`, so even if we leave the old service entry in place
// here, the post-install step re-registers it cleanly.
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  InstalledNssm, TempNssm: String;
  Choice: Integer;
  Progress: TOutputMarqueeProgressWizardPage;
begin
  Result := '';
  NeedsRestart := False;

  InstalledNssm := ExpandConstant('{app}\bin\nssm.exe');
  if FileExists(InstalledNssm) then
  begin
    Log('Stopping LayerPal service before file copy...');
    RunNssm(InstalledNssm, 'stop {#ServiceName}');
    Sleep(1500);
  end;

  Choice := ImportChoice();
  if not BambuddyServiceFound and (Choice = ImportSkip) then
    exit;

  ExtractTemporaryFile('nssm.exe');
  TempNssm := ExpandConstant('{tmp}\nssm.exe');
  if BambuddyServiceFound then
    StopBambuddy(TempNssm);

  if Choice = ImportSkip then
    exit;

  Progress := CreateOutputMarqueeProgressPage('Moving from Bambuddy',
    'Bringing your Bambuddy data into LayerPal. A large print archive can take a few minutes.');
  Progress.Show();
  try
    Progress.Animate();
    if Choice = ImportMove then
      Result := MoveBambuddyData()
    else
      Result := CopyBambuddyData();
  finally
    Progress.Hide();
  end;

  if (Result <> '') and BambuddyServiceFound then
    RestoreBambuddy(TempNssm);
end;
