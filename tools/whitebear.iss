; 使用 Inno Setup 7 编译。由 tools/build.py 传入版本和输出文件名。
#ifndef ProductVersion
  #error Missing ProductVersion
#endif
#ifndef PackageVersion
  #error Missing PackageVersion
#endif
#define AppName "白熊下载器"
#define AppExe "白熊下载器.exe"

[Setup]
AppId={{BB379621-7E40-4D13-96BB-D1DF2ADFA156}
AppName={#AppName}
AppVersion={#PackageVersion}
AppPublisher=poposjj
AppPublisherURL=https://github.com/poposjj/WhiteBear-Downloader
AppSupportURL=https://github.com/poposjj/WhiteBear-Downloader/issues
AppUpdatesURL=https://github.com/poposjj/WhiteBear-Downloader/releases
VersionInfoVersion={#ProductVersion}.0
VersionInfoCompany=poposjj
VersionInfoDescription={#AppName} 安装程序
VersionInfoProductName={#AppName}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
DefaultDirName=C:\Program Files\{#AppName}
DisableDirPage=no
DisableProgramGroupPage=yes
UsePreviousAppDir=yes
UsePreviousTasks=yes
WizardStyle=modern dynamic
SetupIconFile=..\assets\logo.ico
UninstallDisplayIcon={app}\{#AppExe}
OutputDir=..\dist
OutputBaseFilename=WhiteBear-Downloader-{#PackageVersion}-win64-Setup
Compression=lzma2/normal
SolidCompression=yes
CloseApplications=yes
RestartApplications=no
ChangesAssociations=no

[Languages]
Name: "zhcn"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Messages]
SelectDirLabel3=白熊下载器将安装到以下文件夹。安装完成后，桌面会自动添加快捷方式。
SelectTasksLabel2=桌面快捷方式会自动创建。下列选项均可取消。之前已关闭的在线同步不会因重装而开启，可在软件设置中重新开启。

[Tasks]
Name: "autostart"; Description: "登录 Windows 时自动启动白熊下载器（所有用户）"; Flags: unchecked
Name: "presence"; GroupDescription: "在线统计（仅当前用户，可在设置中关闭）"; Description: "同步在线状态，允许作者查看公网 IP、随机安装编号和使用时间"

[Files]
Source: "..\dist\白熊下载器\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
Type: files; Name: "{commonstartup}\{#AppName}（登录时启动）.lnk"; Check: not WizardIsTaskSelected('autostart')

[Icons]
Name: "{commondesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"
Name: "{commonprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"
Name: "{commonstartup}\{#AppName}（登录时启动）"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: autostart

[Run]
; Only record a visible install choice in the original user's profile. No network requests here.
Filename: "{app}\{#AppExe}"; Parameters: "--setup-presence on"; Tasks: presence; Flags: runasoriginaluser skipifsilent waituntilterminated
Filename: "{app}\{#AppExe}"; Parameters: "--setup-presence off"; Tasks: not presence; Flags: runasoriginaluser skipifsilent waituntilterminated
Filename: "{app}\{#AppExe}"; Description: "启动白熊下载器"; Flags: postinstall nowait skipifsilent runasoriginaluser unchecked
