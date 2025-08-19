[Setup]
AppName=NetMonitor
AppVersion=1.0
DefaultDirName={autopf}\NetMonitor
DefaultGroupName=NetMonitor
UninstallDisplayIcon={app}\netmonitor.exe
OutputBaseFilename=NetMonitorInstaller
Compression=lzma
SolidCompression=yes
SetupIconFile="C:\Diksha\Python Project\internet_Speed_app\assets\netmonitor.ico"

[Files]
Source: "C:\Diksha\Python Project\internet_Speed_app\dist\netmonitor.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "C:\Diksha\Python Project\internet_Speed_app\assets\netmonitor.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\NetMonitor"; Filename: "{app}\netmonitor.exe"; IconFilename: "{app}\netmonitor.ico"
Name: "{group}\Uninstall NetMonitor"; Filename: "{uninstallexe}"
Name: "{commondesktop}\NetMonitor"; Filename: "{app}\netmonitor.exe"; IconFilename: "{app}\netmonitor.ico"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional icons:"

[Run]
Filename: "{app}\netmonitor.exe"; Description: "Launch NetMonitor"; Flags: nowait postinstall skipifsilent
