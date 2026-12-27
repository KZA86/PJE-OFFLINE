; Compilado por empacotar.ps1.
#define Versao "0.5.0"

[Setup]
; O AppId identifica o aplicativo nas atualizações e deve permanecer o mesmo.
AppId={{AA0A474E-0BEB-4FDA-9208-B5C1802EB900}
AppMutex=PJeOffline
AppName=PJe Offline
AppVersion={#Versao}
AppVerName=PJe Offline {#Versao}
VersionInfoVersion={#Versao}
DefaultDirName={autopf}\PJe Offline
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
SetupIconFile=icone.ico
UninstallDisplayIcon={app}\PJe Offline.exe
WizardStyle=modern
OutputDir=dist
OutputBaseFilename=PJe-Offline-Setup-{#Versao}

[Languages]
Name: "ptbr"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; Remove bibliotecas da versão anterior. A biblioteca do usuário fica em outra pasta.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\PJe Offline\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs
Source: "LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
; A AGPL exige oferecer o código-fonte a quem recebe o programa.
Source: "LICENSE"; DestDir: "{app}\codigo-fonte"; Flags: ignoreversion
Source: ".gitignore"; DestDir: "{app}\codigo-fonte"; Flags: ignoreversion
Source: "Iniciar.bat"; DestDir: "{app}\codigo-fonte"; Flags: ignoreversion
Source: "LEIA-ME.txt"; DestDir: "{app}\codigo-fonte"; Flags: ignoreversion
Source: "README.md"; DestDir: "{app}\codigo-fonte"; Flags: ignoreversion
Source: "app.py"; DestDir: "{app}\codigo-fonte"; Flags: ignoreversion
Source: "empacotar.ps1"; DestDir: "{app}\codigo-fonte"; Flags: ignoreversion
Source: "icone.ico"; DestDir: "{app}\codigo-fonte"; Flags: ignoreversion
Source: "instalador.iss"; DestDir: "{app}\codigo-fonte"; Flags: ignoreversion
Source: "library.py"; DestDir: "{app}\codigo-fonte"; Flags: ignoreversion
Source: "ocr_windows.ps1"; DestDir: "{app}\codigo-fonte"; Flags: ignoreversion
Source: "reader_ui.py"; DestDir: "{app}\codigo-fonte"; Flags: ignoreversion
Source: "test_app.py"; DestDir: "{app}\codigo-fonte"; Flags: ignoreversion
Source: "updates.py"; DestDir: "{app}\codigo-fonte"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\PJe Offline"; Filename: "{app}\PJe Offline.exe"
Name: "{autodesktop}\PJe Offline"; Filename: "{app}\PJe Offline.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\PJe Offline.exe"; Description: "{cm:LaunchProgram,PJe Offline}"; Flags: nowait postinstall skipifsilent
