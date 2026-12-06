; Inno Setup 6 script: wraps the PyInstaller output into BrightnessTool-Setup.exe.
; Per-user install (no admin prompt), Start menu + optional desktop/startup shortcuts.
#ifndef AppVersion
  #define AppVersion "0.3.0"
#endif

[Setup]
AppId={{6B0D3E3A-5C1B-4E8F-9A63-1F0B6E2C7D41}
AppName=Brightness Tool
AppVersion={#AppVersion}
AppPublisher=Brightness Tool
DefaultDirName={localappdata}\Programs\BrightnessTool
DefaultGroupName=Brightness Tool
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=BrightnessTool-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\BrightnessTool.exe
CloseApplications=force

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: checkedonce
Name: "startup"; Description: "Start with Windows (in the tray)"; Flags: unchecked

[Files]
Source: "..\dist\BrightnessTool\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{userprograms}\Brightness Tool"; Filename: "{app}\BrightnessTool.exe"
Name: "{userdesktop}\Brightness Tool"; Filename: "{app}\BrightnessTool.exe"; Tasks: desktopicon
Name: "{userstartup}\Brightness Tool"; Filename: "{app}\BrightnessTool.exe"; Parameters: "--tray"; Tasks: startup

[Run]
Filename: "{app}\BrightnessTool.exe"; Description: "Start Brightness Tool now"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: files; Name: "{userdesktop}\Brightness Tool.lnk"
Type: files; Name: "{userstartup}\Brightness Tool.lnk"
