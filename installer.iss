; Script opcional de Inno Setup para generar EloForgeSetup.exe (instalador 1 clic)
; Requiere compilar primero con build_exe.bat -> dist\EloForge\*

[Setup]
AppName=EloForge
AppVersion=2.3.0
AppPublisher=EloForge
DefaultDirName={localappdata}\Programs\EloForge
DefaultGroupName=EloForge
OutputDir=dist
OutputBaseFilename=EloForgeSetup
SetupIconFile=coach.ico
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=lowest
UninstallDisplayIcon={app}\EloForge.exe

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "Crear acceso directo en el Escritorio"; GroupDescription: "Accesos directos:"

[Files]
Source: "dist\EloForge\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\EloForge"; Filename: "{app}\EloForge.exe"; IconFilename: "{app}\EloForge.exe"
Name: "{autodesktop}\EloForge"; Filename: "{app}\EloForge.exe"; IconFilename: "{app}\EloForge.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\EloForge.exe"; Description: "Iniciar EloForge ahora"; Flags: nowait postinstall skipifsilent
