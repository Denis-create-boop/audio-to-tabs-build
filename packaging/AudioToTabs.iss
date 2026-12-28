#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif

[Setup]
AppId={{49C19B13-80A4-47CB-9B9B-B0DDCC0C6F18}
AppName=Audio to Tabs
AppVersion={#AppVersion}
AppPublisher=Audio to Tabs
DefaultDirName={localappdata}\Programs\AudioToTabs
DisableDirPage=no
DefaultGroupName=Audio to Tabs
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0
Uninstallable=yes
CreateUninstallRegKey=yes
UninstallDisplayName=Audio to Tabs
UninstallDisplayIcon={app}\AudioToTabs.exe
OutputDir=..
OutputBaseFilename=AudioToTabs-Setup-Windows-x64
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
RedirectionGuard=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; Includes the verified onedir bundle and all accompanying licenses, including
; LGPL Python source files. No downloads or extra dependencies occur in Setup.
Source: "..\dist\AudioToTabs\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Audio to Tabs"; Filename: "{app}\AudioToTabs.exe"; WorkingDir: "{app}"
Name: "{group}\{cm:UninstallProgram,Audio to Tabs}"; Filename: "{uninstallexe}"
Name: "{userdesktop}\Audio to Tabs"; Filename: "{app}\AudioToTabs.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\AudioToTabs.exe"; Description: "{cm:LaunchProgram,Audio to Tabs}"; Flags: nowait postinstall skipifsilent unchecked

[CustomMessages]
english.CleanupQuestion=Also delete the downloaded FFmpeg and Demucs cache (models and tools)? You can download them again later. Your audio files, saved tablature and settings are not deleted.
russian.CleanupQuestion=Удалить также загруженный кэш FFmpeg и Demucs (модели и инструменты)? Позже их можно загрузить снова. Ваши аудиофайлы, сохранённые табулатуры и настройки не удаляются.
english.CleanupFailed=Some cached components could not be removed. Your other files have been left untouched.
russian.CleanupFailed=Не удалось удалить часть кэшированных компонентов. Остальные файлы не затронуты.

[Code]
function GetFileAttributesW(const lpFileName: String): LongWord;
  external 'GetFileAttributesW@kernel32.dll stdcall';

function PlainDirectory(const Path: String): Boolean;
var
  Attr: LongWord;
begin
  Attr := GetFileAttributesW(Path);
  { Refuse directory junctions/symlinks and missing paths. }
  Result := (Attr <> $FFFFFFFF) and ((Attr and $10) <> 0) and
    ((Attr and $400) = 0);
end;

function RemoveKnownFile(const Path: String): Boolean;
begin
  Result := not FileExists(Path);
  if not Result then
    Result := DeleteFile(Path);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Base, Bin, Models, Demucs: String;
  OK: Boolean;
begin
  if (CurUninstallStep <> usPostUninstall) or UninstallSilent then
    Exit;
  Base := ExpandConstant('{localappdata}\AudioToTabs');
  Bin := Base + '\bin';
  Models := Base + '\models';
  Demucs := Models + '\demucs';
  if not PlainDirectory(Base) then
    Exit;
  if not (DirExists(Bin) or DirExists(Demucs)) then
    Exit;
  { Cache is deliberately not in [UninstallDelete]. Default answer is No. }
  if MsgBox(CustomMessage('CleanupQuestion'), mbConfirmation,
      MB_YESNO or MB_DEFBUTTON2) <> IDYES then
    Exit;

  { Delete only exact cache file names. Never remove recursively, never follow
    user-supplied override paths, never touch settings.json or saved audio/GP5. }
  OK := True;
  if PlainDirectory(Bin) then begin
    if not RemoveKnownFile(Bin + '\ffmpeg.exe') then OK := False;
    RemoveDir(Bin);
  end else if DirExists(Bin) then OK := False;
  if PlainDirectory(Models) then begin
    if PlainDirectory(Demucs) then begin
      if not RemoveKnownFile(Demucs + '\5c90dfd2-34c22ccb.th') then OK := False;
      if not RemoveKnownFile(Demucs + '\htdemucs_6s.yaml') then OK := False;
      RemoveDir(Demucs);
    end else if DirExists(Demucs) then OK := False;
    RemoveDir(Models);
  end else if DirExists(Models) then OK := False;
  RemoveDir(Base);
  if not OK then
    MsgBox(CustomMessage('CleanupFailed'), mbInformation, MB_OK);
end;
