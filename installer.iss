; Inno Setup script - Environmental Logger
[Setup]
AppName=Environmental Logger
AppVersion=1.1.0
AppPublisher=Don Zalmrol
AppPublisherURL=https://github.com/DonZalmrol/Environmental-Logger-with-ESP32
DefaultDirName={autopf}\Environmental Logger
DefaultGroupName=Environmental Logger
OutputBaseFilename=EnvironmentalLoggerSetup
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\EnvironmentalLogger.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Files]
Source: "dist\EnvironmentalLogger.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Environmental Logger";           Filename: "{app}\EnvironmentalLogger.exe"
Name: "{group}\Uninstall Environmental Logger";  Filename: "{uninstallexe}"
Name: "{autodesktop}\Environmental Logger";      Filename: "{app}\EnvironmentalLogger.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional icons:"; Flags: checked

[Run]
Filename: "{app}\EnvironmentalLogger.exe"; Description: "Launch Environmental Logger"; Flags: nowait postinstall skipifsilent
