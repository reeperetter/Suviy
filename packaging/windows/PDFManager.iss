; Інсталятор PDF Manager (Inno Setup 6). Збирається в CI командою:
;   iscc /DAppVersion=1.0.0 packaging\windows\PDFManager.iss
; Встановлення за замовчуванням - у профіль користувача (без прав адміністратора),
; тому тека models поряд із програмою доступна для запису.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{B6E1A0C2-5D3E-4B7A-9C41-7F2D8E6A1C55}
AppName=PDF Manager
AppVersion={#AppVersion}
AppVerName=PDF Manager {#AppVersion}
AppPublisher=reeperetter
AppPublisherURL=https://github.com/reeperetter/pdf-manager
AppSupportURL=https://github.com/reeperetter/pdf-manager/issues
AppUpdatesURL=https://github.com/reeperetter/pdf-manager/releases
DefaultDirName={autopf}\PDF Manager
DefaultGroupName=PDF Manager
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\dist-installer
OutputBaseFilename=PDFManager-Setup
SetupIconFile=..\..\PDFManager.ico
UninstallDisplayIcon={app}\PDFManager.exe
LicenseFile=..\..\LICENSE
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "ukrainian"; MessagesFile: "compiler:Languages\Ukrainian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\..\dist\PDFManager\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\PDF Manager"; Filename: "{app}\PDFManager.exe"
Name: "{autodesktop}\PDF Manager"; Filename: "{app}\PDFManager.exe"; Tasks: desktopicon

[Run]
; Звичайне встановлення: пропонуємо запустити.
Filename: "{app}\PDFManager.exe"; Description: "{cm:LaunchProgram,PDF Manager}"; Flags: nowait postinstall skipifsilent
; Тихе оновлення з самої програми: запускаємо нову версію автоматично.
Filename: "{app}\PDFManager.exe"; Flags: nowait; Check: WizardSilent

[UninstallDelete]
; Завантажена модель перекладу (сотні МБ) не повинна лишатися після видалення.
Type: filesandordirs; Name: "{app}\models"
