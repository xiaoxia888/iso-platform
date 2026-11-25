#ifndef ProductId
  #define ProductId "NJNCC.PDMSIsoWorkbench"
#endif
#ifndef ProductName
  #define ProductName "管道出图"
#endif

[Setup]
AppId={#ProductId}
AppName={#ProductName}
AppVersion={#PackageVersion}
VersionInfoVersion={#PackageVersion}
AppMutex=Local\NJNCC.PDMSIsoWorkbench
DefaultDirName={localappdata}\Programs\NJNCC\PDMSIsoWorkbench
DefaultGroupName={#ProductName}
UsePreviousAppDir=yes
DisableDirPage=auto
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\PDMSIsoWorkbench.exe
UninstallDisplayName={#ProductName}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0
CloseApplications=no
WizardStyle=modern
Compression=lzma2/fast
SolidCompression=yes
OutputBaseFilename=PDMSIsoWorkbench-Setup-{#PackageVersion}

[Languages]
Name: "zhcn"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[Files]
Source: "{#StagingDir}\MicrosoftEdgeWebView2RuntimeInstallerX64.exe"; Flags: dontcopy nocompression
Source: "{#StagingDir}\payload\*"; DestDir: "{app}\versions\{#PackageVersion}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "{#StagingDir}\host\*.dll"; DestDir: "{app}"; Excludes: "Microsoft.Web.WebView2.Wpf.dll"; Flags: ignoreversion
Source: "{#StagingDir}\host\licenses\*"; DestDir: "{app}\licenses"; Flags: ignoreversion
Source: "{#StagingDir}\host\PDMSIsoWorkbench.exe.config"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#StagingDir}\host\PDMSIsoWorkbench.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#ProductName}"; Filename: "{app}\PDMSIsoWorkbench.exe"
Name: "{userdesktop}\{#ProductName}"; Filename: "{app}\PDMSIsoWorkbench.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\PDMSIsoWorkbench.exe"; Description: "打开{#ProductName}"; Flags: nowait postinstall skipifsilent

[Code]
const
  WebView2RegistryKey = 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  WebView2Installer = 'MicrosoftEdgeWebView2RuntimeInstallerX64.exe';

procedure InitializeWizard;
begin
  if RegKeyExists(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{#ProductId}_is1') then
    WizardForm.Caption := '更新{#ProductName}';
end;

function HasWebView2Runtime(RootKey: Integer): Boolean;
var
  Version: String;
begin
  Result := RegQueryStringValue(RootKey, WebView2RegistryKey, 'pv', Version)
    and (Version <> '') and (Version <> '0.0.0.0');
end;

function WebView2Installed: Boolean;
begin
  Result := HasWebView2Runtime(HKLM32) or HasWebView2Runtime(HKCU);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ExitCode: Integer;
begin
  Result := '';
  if not IsDotNetInstalled(net48, 0) then
    Result := '此工作台需要 Windows 上的 .NET Framework 4.8 或更高版本。'
  else if not WebView2Installed then
  begin
    ExtractTemporaryFile(WebView2Installer);
    if not Exec(ExpandConstant('{tmp}\') + WebView2Installer, '/silent /install',
                '', SW_HIDE, ewWaitUntilTerminated, ExitCode) then
      Result := '无法启动随包提供的 WebView2 运行时安装程序。'
    else if not WebView2Installed then
      Result := 'WebView2 运行时安装未完成。返回码 ' + IntToStr(ExitCode) + '。';
  end;
end;
