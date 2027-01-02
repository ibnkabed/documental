; Documental's installer (Inno Setup 6), made by tools/build.py, which passes AppVersion, SourceDir and OutputDir.
; It installs for this user alone, so it asks for no administrator.
#define AppName "Documental"
#define AppExe "documental.exe"
#define Prog "com.ibnkabed.documental"

[Setup]
AppId={{5E0B7C52-9D1F-4C36-8E7A-2B64D3A1F0C8}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=IbnKabed
AppPublisherURL=https://github.com/ibnkabed/documental-desktop
AppSupportURL=https://ibnkabed-support.pages.dev/?app=documental
AppCopyright=Copyright (c) 2026 IbnKabed
DefaultDirName={localappdata}\Programs\IbnKabed\Documental
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.19041
OutputDir={#OutputDir}
OutputBaseFilename=Documental-Setup
SetupIconFile=..\app\assets\app-icon\ibnkabed\documental.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
LicenseFile=..\LICENSE
Compression=lzma2/max
LZMAUseSeparateProcess=yes
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=auto
ChangesAssociations=yes
CloseApplications=force
VersionInfoVersion={#AppVersion}.0
VersionInfoCompany=IbnKabed
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} Setup

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "ar"; MessagesFile: "compiler:Languages\Arabic.isl"

[CustomMessages]
en.Desktop=Create a desktop shortcut
ar.Desktop=إنشاء اختصار على سطح المكتب
en.Document=Documental document
ar.Document=مستند Documental
en.Pdf=PDF document
ar.Pdf=ملف PDF
en.Opens=Opens PDF files, documents and pictures, and converts them
ar.Opens=يفتح ملفات PDF والمستندات والصور ويحوّلها
en.Data=Delete Documental's settings, saved signatures and downloaded models too?
ar.Data=هل تُحذف إعدادات Documental وتواقيعك المحفوظة والنماذج المنزّلة أيضًا؟

[Tasks]
Name: "desktopicon"; Description: "{cm:Desktop}"; Flags: unchecked

[InstallDelete]
Type: filesandordirs; Name: "{app}\engines"
Type: filesandordirs; Name: "{app}\runtime"
Type: filesandordirs; Name: "{app}\LanguageTool"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "{#Prog}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon; AppUserModelID: "{#Prog}"
Name: "{usersendto}\{#AppName}"; Filename: "{app}\{#AppExe}"; Parameters: "--convert"; AppUserModelID: "{#Prog}"

[Registry]
Root: HKA; Subkey: "Software\Classes\{#Prog}.document"; ValueType: string; ValueData: "{cm:Document}"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\{#Prog}.document\DefaultIcon"; ValueType: string; ValueData: "{app}\{#AppExe},0"
Root: HKA; Subkey: "Software\Classes\{#Prog}.document\shell\open\command"; ValueType: string; ValueData: """{app}\{#AppExe}"" ""%1"""
Root: HKA; Subkey: "Software\Classes\{#Prog}.pdf"; ValueType: string; ValueData: "{cm:Pdf}"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\{#Prog}.pdf\DefaultIcon"; ValueType: string; ValueData: "{app}\{#AppExe},-2"
Root: HKA; Subkey: "Software\Classes\{#Prog}.pdf\shell\open\command"; ValueType: string; ValueData: """{app}\{#AppExe}"" ""%1"""
Root: HKA; Subkey: "Software\IbnKabed\Documental"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\IbnKabed\Documental\Capabilities"; ValueType: string; ValueName: "ApplicationName"; ValueData: "{#AppName}"
Root: HKA; Subkey: "Software\IbnKabed\Documental\Capabilities"; ValueType: string; ValueName: "ApplicationDescription"; ValueData: "{cm:Opens}"
Root: HKA; Subkey: "Software\RegisteredApplications"; ValueType: string; ValueName: "IbnKabed.Documental"; ValueData: "Software\IbnKabed\Documental\Capabilities"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /IM {#AppExe}"; Flags: runhidden; RunOnceId: "StopApp"

[Code]
{ The kinds the app opens: engines/image_open.py and engines/office.py (tests/test_window.py compares them). }
const
  Kinds = '.pdf ' +
    '.jpg .jpeg .jfif .png .webp .bmp .tif .tiff .gif .avif .ico .jp2 .j2k .tga .pcx .psd .ppm .pgm .pbm .dds ' +
    '.heic .heif .hif .dng .cr2 .cr3 .nef .nrw .arw .orf .rw2 .raf .pef .srw .svg ' +
    '.docx .docm .dotx .dotm .xlsx .xlsm .xltx .xltm .pptx .pptm .ppsx .ppsm .potx .potm .txt .md .log ' +
    '.doc .dot .rtf .xls .xlt .csv .tsv .odt .ott .ods .ots .odp .otp .ppt .pps ' +
    '.vsdx .vsdm .vstx .vstm .odg .otg ' +
    '.epub .fb2 .mobi .xps .oxps .cbz .html .htm .xhtml .eml .msg ';

procedure EachKind(Install: Boolean);
var
  Left, Kind, Id: String;
  At: Integer;
begin
  Left := Kinds;
  At := Pos(' ', Left);
  while At > 0 do begin
    Kind := Copy(Left, 1, At - 1);
    Delete(Left, 1, At);
    if Kind = '.pdf' then Id := '{#Prog}.pdf' else Id := '{#Prog}.document';
    if Install then begin
      RegWriteStringValue(HKA, 'Software\Classes\' + Kind + '\OpenWithProgids', Id, '');
      RegWriteStringValue(HKA, 'Software\IbnKabed\Documental\Capabilities\FileAssociations', Kind, Id);
    end else
      RegDeleteValue(HKA, 'Software\Classes\' + Kind + '\OpenWithProgids', Id);
    At := Pos(' ', Left);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then EachKind(True);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then EachKind(False);
  { A silent uninstall keeps the user's data. }
  if (CurUninstallStep = usPostUninstall) and not UninstallSilent then
    if DirExists(ExpandConstant('{userappdata}\IbnKabed\Documental')) then
      if MsgBox(CustomMessage('Data'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(ExpandConstant('{userappdata}\IbnKabed\Documental'), True, True, True);
end;
