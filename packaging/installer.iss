; Inno Setup 6 script for ND2Studio Windows installer (per-user, no admin required)
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{8D6B2A1E-5D49-4F0E-9F1A-6E2A3C7D9B41}
AppName=ND2Studio
AppVersion={#AppVersion}
AppPublisher=ND2Studio Contributors
DefaultDirName={localappdata}\ND2Studio
DefaultGroupName=ND2Studio
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=ND2Studio-{#AppVersion}-Windows-x64-Setup
SetupIconFile=..\assets\icon.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "sendtoicon"; Description: "Add to Right-Click 'Send to' menu"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\ND2Studio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\ND2Studio"; Filename: "{app}\ND2Studio.exe"; IconFilename: "{app}\assets\icon.ico"
Name: "{group}\Uninstall ND2Studio"; Filename: "{uninstallexe}"
Name: "{userdesktop}\ND2Studio"; Filename: "{app}\ND2Studio.exe"; IconFilename: "{app}\assets\icon.ico"; Tasks: desktopicon
Name: "{usersendto}\ND2Studio"; Filename: "{app}\ND2Studio.exe"; IconFilename: "{app}\assets\icon.ico"; Tasks: sendtoicon

[Run]
Filename: "{app}\ND2Studio.exe"; Description: "{cm:LaunchProgram,ND2Studio}"; Flags: nowait postinstall skipifsilent
