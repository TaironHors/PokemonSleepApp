#ifndef MyAppVersion
#define MyAppVersion "1.0.0"
#endif

#define MyAppName "Pokemon Sleep"
#define MyAppExeName "PokemonSleep.exe"

[Setup]
AppId={{A4F189B5-96FC-4B05-B847-8C3D0C76C83A}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=PokemonSleepApp
DefaultDirName={localappdata}\Programs\Pokemon Sleep
DefaultGroupName={#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExeName}
OutputDir=dist
OutputBaseFilename=PokemonSleep-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Files]
Source: "dist\PokemonSleep\*"; DestDir: "{app}"; Excludes: "uninstall.bat"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
Type: files; Name: "{app}\uninstall.bat"

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{autoprograms}\Desinstalar {#MyAppName}"; Filename: "{uninstallexe}"

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Iniciar {#MyAppName}"; Flags: postinstall nowait skipifsilent
