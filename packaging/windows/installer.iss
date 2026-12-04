; Inno Setup 6 script. tools/build_app.py runs it when ISCC.exe is on PATH:
;   iscc /DAppVersion=1.0.0 /DSourceDir=..\..\dist\Trofeo Stream /DOutputDir=..\..\dist packaging\windows\installer.iss
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\..\dist\Trofeo Stream"
#endif
#ifndef OutputDir
  #define OutputDir "..\..\dist"
#endif

[Setup]
AppId={{6F3E2B51-8C4A-4D2B-9E57-1A0C7B3D9F16}
AppName=Trofeo Stream
AppVersion={#AppVersion}
AppPublisher=Trofeo Display
AppPublisherURL=https://github.com/yeiloo/trofeo-stream
DefaultDirName={autopf}\Trofeo Stream
DefaultGroupName=Trofeo Stream
DisableProgramGroupPage=yes
OutputDir={#OutputDir}
OutputBaseFilename=TrofeoStream-{#AppVersion}-windows-x64-setup
SetupIconFile=..\..\build\icons\icon.ico
UninstallDisplayIcon={app}\TrofeoStream.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequiredOverridesAllowed=dialog
LicenseFile=..\..\LICENSE

[Languages]
Name: "chs"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"; Flags: skipifnotexists
Name: "en"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Trofeo Stream"; Filename: "{app}\TrofeoStream.exe"; AppUserModelID: "Trofeo.TrofeoStream"
Name: "{autodesktop}\Trofeo Stream"; Filename: "{app}\TrofeoStream.exe"; Tasks: desktopicon; AppUserModelID: "Trofeo.TrofeoStream"

[Run]
Filename: "{app}\TrofeoStream.exe"; Description: "{cm:LaunchProgram,Trofeo Stream}"; Flags: nowait postinstall skipifsilent
