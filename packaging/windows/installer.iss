#define AppName "PlugScribe"
#ifndef AppVersion
#error AppVersion must be supplied by build.ps1 (ISCC /DAppVersion=<version>)
#endif
[Setup]
AppId={{9C7DE0B7-6D25-4A7D-BE3F-6E5A5E3B3E01}}
AppName={#AppName}
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\PlugScribe
DefaultGroupName={#AppName}
ArchitecturesInstallIn64BitMode=x64compatible
ArchitecturesAllowed=x64compatible
PrivilegesRequired=lowest
OutputBaseFilename=PlugScribe-{#AppVersion}-windows-x64
OutputDir=..\..\build\windows-beta3\installer
Uninstallable=yes
SetupIconFile=PlugScribe.ico
UninstallDisplayIcon={app}\assets\PlugScribe.ico
[Files]
Source: "..\..\build\windows-beta3\shell\*"; DestDir: "{app}\shell"; Flags: recursesubdirs ignoreversion
Source: "..\..\build\windows-beta3\backend\*"; DestDir: "{app}\backend"; Flags: recursesubdirs ignoreversion
Source: "..\..\third_party\webview2\MicrosoftEdgeWebView2RuntimeInstallerX64.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall ignoreversion
Source: "PlugScribe.ico"; DestDir: "{app}\assets"; Flags: ignoreversion
Source: "..\..\assets\tray\windows\*.ico"; DestDir: "{app}\shell\assets\tray"; Flags: ignoreversion
[InstallDelete]
; Frontend assets are content-hashed and change name between builds, and an
; upgrade only adds and overwrites files. Without this, every earlier build's
; assets stay next to the current ones and the install directory keeps growing.
Type: filesandordirs; Name: "{app}\backend\_internal\plugscribe\static"
[Icons]
Name: "{group}\PlugScribe"; Filename: "{app}\shell\PlugScribe.Shell.exe"; IconFilename: "{app}\assets\PlugScribe.ico"
Name: "{userdesktop}\PlugScribe"; Filename: "{app}\shell\PlugScribe.Shell.exe"; IconFilename: "{app}\assets\PlugScribe.ico"; Tasks: desktopicon
[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked
[Run]
Filename: "{tmp}\MicrosoftEdgeWebView2RuntimeInstallerX64.exe"; Parameters: "/silent /install"; Check: NeedsWebView2; Flags: waituntilterminated
Filename: "{app}\shell\PlugScribe.Shell.exe"; Description: "Launch PlugScribe"; Flags: nowait postinstall skipifsilent
[Code]
function WebView2Present(): Boolean; forward;
function NeedsWebView2(): Boolean;
begin
  Result := not WebView2Present();
end;
function WebView2Present(): Boolean;
var
  Version: String;
begin
  Result := (RegQueryStringValue(HKCU, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0')) or
            (RegQueryStringValue(HKLM, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0')) or
            (RegQueryStringValue(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0'));
end;
procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and (not WebView2Present()) then begin
    MsgBox('WebView2 Runtime installation could not be verified.', mbError, MB_OK);
    Abort();
  end;
end;
