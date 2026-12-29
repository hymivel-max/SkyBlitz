; SkyBlitz Windows Installer Script (Inno Setup 6+)
#define MyAppName "SkyBlitz"
#define MyAppVersion "0.3.1"
#define MyAppPublisher "Adwaid & Pacha International"
#define MyAppURL "https://github.com/hymivel-max/SkyBlitz"
#define MyAppExeName "SkyBlitz.exe"

[Setup]
AppId={{8F6C8D2A-3141-4E59-9265-358979323846}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
LicenseFile=..\..\LICENSE.md
OutputDir=..\..\dist
OutputBaseFilename=SkyBlitz-Setup-{#MyAppVersion}
SetupIconFile=..\..\src\freefall\gui\assets\skyblitz_icon.ico
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "D:\skyblits exe\SkyBlitz\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
