Unicode true
ManifestDPIAware true
RequestExecutionLevel user
SetCompressor /SOLID lzma
SetCompressorDictSize 16

!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "LogicLib.nsh"

Name "FinSight 投研工作台"
OutFile "${OUTPUT}"
InstallDir "$LOCALAPPDATA\Programs\FinSight"
InstallDirRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\FinSightWorkbench" "InstallLocation"
VIProductVersion "0.2.0.0"
VIAddVersionKey /LANG=2052 "ProductName" "FinSight 投研工作台"
VIAddVersionKey /LANG=2052 "FileDescription" "FinSight 投研工作台安装程序"
VIAddVersionKey /LANG=2052 "FileVersion" "0.2.0"
VIAddVersionKey /LANG=2052 "ProductVersion" "0.2.0"
VIAddVersionKey /LANG=2052 "LegalCopyright" "FinSight"

Var Integration
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Function .onInit
  SetShellVarContext current
  ${GetParameters} $R0
  ClearErrors
  ${GetOptions} $R0 "/NOINTEGRATION" $R1
  ${If} ${Errors}
    StrCpy $Integration "yes"
  ${Else}
    StrCpy $Integration "no"
  ${EndIf}
  FindWindow $R0 "" "FinSight 投研工作台"
  ${If} $R0 != 0
    MessageBox MB_ICONEXCLAMATION|MB_OK "请先关闭 FinSight 投研工作台，再重新运行安装程序。" /SD IDOK
    Abort
  ${EndIf}
FunctionEnd

Section
  SetOverwrite on
  ClearErrors
  SetOutPath "$INSTDIR\FinSightApp"
  File /r "${APPDIR}\*"
  ${If} ${Errors}
    SetErrorLevel 2
    Abort
  ${EndIf}
  SetOutPath "$INSTDIR"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  ${If} $Integration == "yes"
    CreateShortcut "$SMPROGRAMS\FinSight 投研工作台.lnk" "$INSTDIR\FinSightApp\FinSight.exe"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\FinSightWorkbench" "DisplayName" "FinSight 投研工作台"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\FinSightWorkbench" "DisplayVersion" "0.2.0"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\FinSightWorkbench" "InstallLocation" "$INSTDIR"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\FinSightWorkbench" "UninstallString" '"$INSTDIR\Uninstall.exe"'
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\FinSightWorkbench" "DisplayIcon" "$INSTDIR\FinSightApp\FinSight.exe"
  ${EndIf}
SectionEnd

Function un.onInit
  FindWindow $R0 "" "FinSight 投研工作台"
  ${If} $R0 != 0
    MessageBox MB_ICONEXCLAMATION|MB_OK "请先关闭 FinSight 投研工作台。" /SD IDOK
    Abort
  ${EndIf}
FunctionEnd

Section "Uninstall"
  SetShellVarContext current
  ReadRegStr $R0 HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\FinSightWorkbench" "InstallLocation"
  ${If} $R0 == $INSTDIR
    Delete "$SMPROGRAMS\FinSight 投研工作台.lnk"
    DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\FinSightWorkbench"
  ${EndIf}
  RMDir /r "$INSTDIR\FinSightApp"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
