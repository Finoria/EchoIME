Unicode true
RequestExecutionLevel user
ManifestDPIAware true
SetCompressor /SOLID zlib
CRCCheck force
!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "x64.nsh"
!include "WinVer.nsh"
!define PRODUCT "Echo 回声拼音 · 独立版"
!define UNKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\EchoIME-Solo-r168"
!define LINK "Echo 回声拼音（独立版）.lnk"
!define HOME "EchoIME-Solo-r168"
Name "${PRODUCT}"
OutFile "EchoIME-r168-beta.1-Windows-x64-Setup.exe"
VIProductVersion "0.168.0.1"
VIAddVersionKey "ProductName" "${PRODUCT}"
VIAddVersionKey "FileVersion" "r168 Beta 1"
VIAddVersionKey "FileDescription" "Echo IME Windows x64 Setup"
VIAddVersionKey "LegalCopyright" "Echo IME contributors"
BrandingText "Echo IME    /    r168 Beta 1"
!define MUI_ICON "payload\icons\echo.ico"
!define MUI_UNICON "payload\icons\echo.ico"
!define MUI_WELCOMEPAGE_TITLE "安装 Echo 回声拼音"
!define MUI_WELCOMEPAGE_TEXT "独立版  ·  Windows x64  ·  r168 Beta 1$\r$\n$\r$\n内置拼音词库和水杉 8M 模型。安装到当前用户目录，自动创建桌面和开始菜单快捷方式。请预留 1 GB 空间。$\r$\n$\r$\n安装后可以直接试打。需要在其他软件里输入时，再打开「注册组件」并确认管理员提示。$\r$\n$\r$\n不会自动切换默认输入法。"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_FUNCTION StartEcho
!define MUI_FINISHPAGE_RUN_TEXT "打开 Echo 回声拼音"
!define MUI_FINISHPAGE_TEXT "已通过拼音、模型和续写自检。$\r$\n$\r$\n点击「打开试打」，输入 wojt 再按空格，试试「我今天」。$\r$\n$\r$\n要在其他软件里输入，请按首页提示启用系统输入。"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"
Var mode

!macro EchoLink folder
  CreateShortcut "${folder}\${LINK}" "$INSTDIR\app\runtime\pythonw.exe" '-I -B -X utf8 "$INSTDIR\app\release_home.py"' "$INSTDIR\app\icons\echo.ico"
!macroend

!macro RemoveApp action failure
  ClearErrors
  IfFileExists "$INSTDIR\app\runtime\pythonw.exe" +2
    Goto ${failure}
  IfFileExists "$INSTDIR\app\runtime\python.exe" +2
    Goto ${failure}
  FileOpen $0 "$INSTDIR\app\runtime\pythonw.exe" a
  IfErrors ${failure}
  FileClose $0
  FileOpen $0 "$INSTDIR\app\runtime\python.exe" a
  IfErrors ${failure}
  FileClose $0
  ExecWait '"$INSTDIR\app\runtime\pythonw.exe" -I -B -X utf8 "$INSTDIR\app\release_home.py" ${action}' $0
  IfErrors ${failure}
  StrCmp $0 0 +2
    Goto ${failure}
  !include "remove-files.nsh"
  IfFileExists "$INSTDIR\app\*.*" ${failure}
!macroend

Function .onInit
  ${Unless} ${IsNativeAMD64}
    MessageBox MB_ICONSTOP "此版本适用于 x64 架构的 Windows 10 或 11。" /SD IDOK
    Abort
  ${EndUnless}
  ${Unless} ${AtLeastWin10}
    MessageBox MB_ICONSTOP "请使用 Windows 10 或 11。" /SD IDOK
    Abort
  ${EndUnless}
  StrCpy $INSTDIR "$LOCALAPPDATA\${HOME}"
  StrCpy $mode "install"
  ${GetParameters} $0
  ${If} $0 == "/VERIFY"
    StrCpy $mode "verify"
    SetSilent silent
  ${EndIf}
FunctionEnd

Function StartEcho
  SetOutPath "$INSTDIR\app"
  Exec '"$INSTDIR\app\runtime\pythonw.exe" -I -B -X utf8 "$INSTDIR\app\release_home.py"'
FunctionEnd

Section
  InitPluginsDir
  SetOutPath "$PLUGINSDIR"
  File "release_stage.py"
  File "deploy.py"
  SetOutPath "$PLUGINSDIR\payload"
  File /r "payload\*"
  SetOutPath "$PLUGINSDIR"
  DetailPrint "正在校验词库、试运行输入引擎并安装应用…"
  ClearErrors
  ExecWait '"$PLUGINSDIR\payload\runtime\pythonw.exe" -I -B -X utf8 "$PLUGINSDIR\release_stage.py" $mode' $0
  IfErrors failed
  StrCmp $0 0 +2
    Goto failed
  ${If} $mode == "verify"
    StrCpy $INSTDIR "$PLUGINSDIR\测试 用户"
    SetOutPath "$INSTDIR\app"
    !insertmacro EchoLink "$PLUGINSDIR"
    IfErrors failed
    IfFileExists "$PLUGINSDIR\${LINK}" +2
      Goto failed
    SetOutPath "$PLUGINSDIR"
    WriteUninstaller "$INSTDIR\Uninstall.exe"
    IfErrors failed
    !insertmacro RemoveApp "--verify-only" failed
    Goto finished
  ${EndIf}
  SetOutPath "$INSTDIR"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  IfErrors failed
  WriteRegStr HKCU "${UNKEY}" "DisplayName" "${PRODUCT}"
  WriteRegStr HKCU "${UNKEY}" "DisplayVersion" "r168 Beta 1"
  WriteRegStr HKCU "${UNKEY}" "Publisher" "Finoria"
  WriteRegStr HKCU "${UNKEY}" "DisplayIcon" "$INSTDIR\app\icons\echo.ico"
  WriteRegStr HKCU "${UNKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${UNKEY}" "InstallLocation" "$INSTDIR"
  WriteRegDWORD HKCU "${UNKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNKEY}" "NoRepair" 1
  IfErrors failed
  SetOutPath "$INSTDIR\app"
  !insertmacro EchoLink "$SMPROGRAMS"
  !insertmacro EchoLink "$DESKTOP"
  IfErrors failed
  Goto finished
  failed:
    MessageBox MB_ICONSTOP "安装未完成。请关闭独立版窗口，确认磁盘空间与文件权限。已有程序文件发生改动时，请先备份并检查安装目录。" /SD IDOK
    SetErrorLevel 2
    Abort
  finished:
SectionEnd

Section "Uninstall"
  StrCpy $INSTDIR "$LOCALAPPDATA\${HOME}"
  SetOutPath "$TEMP"
  StrCpy $1 "--remove-component"
  IfSilent 0 +2
    StrCpy $1 "--verify-only"
  !insertmacro RemoveApp "$1" blocked
  Delete "$DESKTOP\${LINK}"
  Delete "$SMPROGRAMS\${LINK}"
  DeleteRegKey HKCU "${UNKEY}"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  Goto end
  blocked:
    MessageBox MB_ICONSTOP "卸载已停止。请先关闭独立版和试打窗口，确认程序目录没有被改动。" /SD IDOK
    SetErrorLevel 2
    Abort
  end:
SectionEnd
