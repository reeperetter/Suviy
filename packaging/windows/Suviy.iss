; Інсталятор Suviy (Inno Setup 6). Збирається в CI командою:
;   iscc /DAppVersion=1.0.0 packaging\windows\Suviy.iss
; Встановлення за замовчуванням - у профіль користувача (без прав адміністратора),
; тому тека models поряд із програмою доступна для запису.
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{B6E1A0C2-5D3E-4B7A-9C41-7F2D8E6A1C55}
AppName=Suviy
AppVersion={#AppVersion}
AppVerName=Suviy {#AppVersion}
AppPublisher=reeperetter
AppPublisherURL=https://github.com/reeperetter/Suviy
AppSupportURL=https://github.com/reeperetter/Suviy/issues
AppUpdatesURL=https://github.com/reeperetter/Suviy/releases
DefaultDirName={autopf}\Suviy
DefaultGroupName=Suviy
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\dist-installer
OutputBaseFilename=Suviy-Setup
SetupIconFile=..\..\Suviy.ico
UninstallDisplayIcon={app}\Suviy.exe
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
Source: "..\..\dist\Suviy\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Suviy"; Filename: "{app}\Suviy.exe"
Name: "{autodesktop}\Suviy"; Filename: "{app}\Suviy.exe"; Tasks: desktopicon

[Run]
; Звичайне встановлення: пропонуємо запустити.
Filename: "{app}\Suviy.exe"; Description: "{cm:LaunchProgram,Suviy}"; Flags: nowait postinstall skipifsilent
; Тихе оновлення з самої програми: запускаємо нову версію автоматично.
Filename: "{app}\Suviy.exe"; Flags: nowait; Check: WizardSilent

[UninstallDelete]
; Завантажена модель перекладу (сотні МБ) не повинна лишатися після видалення.
Type: filesandordirs; Name: "{app}\models"

[InstallDelete]
; Залишки колишньої назви програми (PDF Manager) після оновлення на Suviy.
Type: files; Name: "{app}\PDFManager.exe"
Type: files; Name: "{autoprograms}\PDF Manager.lnk"
Type: files; Name: "{autodesktop}\PDF Manager.lnk"
