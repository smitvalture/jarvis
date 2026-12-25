; Jarvis-<version>-Setup.exe: the window around Update-Jarvis.ps1, and the uninstaller. Built by make-release.py.
;
;   /UPDATE   started by Jarvis itself (src/jarvis/updates.py): no questions, a small window, then Jarvis starts again
;   /HIDDEN   with /UPDATE: Jarvis starts without its window, as it does when Windows starts it
;   /D=folder another folder than the user's Jarvis folder; the last argument, never in quotes

Unicode true
ManifestDPIAware true
RequestExecutionLevel user
SetCompressor /SOLID lzma

!include MUI2.nsh
!include LogicLib.nsh
!include FileFunc.nsh

!define ENTRY "Software\Microsoft\Windows\CurrentVersion\Uninstall\Jarvis"
!define PYTHON "$INSTDIR\.venv\Scripts\pythonw.exe"
!define QUIT_FOR_SETUP 0x8004 ; src/jarvis/tray.py

Name "Jarvis"
OutFile "${OUT}"
BrandingText "Jarvis ${VERSION}"
InstallDir "$PROFILE\Jarvis"
InstallDirRegKey HKCU "${ENTRY}" "InstallLocation"
ShowInstDetails hide
ShowUninstDetails hide
SpaceTexts none
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "Jarvis"
VIAddVersionKey "FileDescription" "Jarvis Setup"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" ""

Var Update
Var Hidden
Var Running
Var Mutex
Var Title
Var Intro
Var Done

!define MUI_ICON "${ART}/logo.ico"
!define MUI_UNICON "${ART}/logo.ico"
!define MUI_HEADERIMAGE
!define MUI_HEADERIMAGE_RIGHT
!define MUI_HEADERIMAGE_BITMAP "${ART}/header.bmp"
!define MUI_WELCOMEFINISHPAGE_BITMAP "${ART}/side.bmp"
!define MUI_ABORTWARNING

!define MUI_WELCOMEPAGE_TITLE "$Title"
!define MUI_WELCOMEPAGE_TEXT "$Intro"
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipWhenUpdating
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE AskToClose
!insertmacro MUI_PAGE_WELCOME
!define MUI_INSTFILESPAGE_FINISHHEADER_TEXT "Jarvis is ready"
!define MUI_INSTFILESPAGE_FINISHHEADER_SUBTEXT " "
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "Jarvis is ready"
!define MUI_FINISHPAGE_TEXT "$Done"
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Start Jarvis"
!define MUI_FINISHPAGE_RUN_FUNCTION Start
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipWhenUpdating
!insertmacro MUI_PAGE_FINISH

!define MUI_COMPONENTSPAGE_NODESC
!define MUI_PAGE_HEADER_TEXT "Remove Jarvis"
!define MUI_PAGE_HEADER_SUBTEXT "What should go?"
!define MUI_COMPONENTSPAGE_TEXT_COMPLIST " "
!define MUI_COMPONENTSPAGE_TEXT_TOP "Jarvis is removed from this computer. Your settings and conversations stay in its folder, unless you tick them here."
!insertmacro MUI_UNPAGE_COMPONENTS
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

; 1 in $Running while the Python of this folder is in use: Windows does not let anyone write to a running program.
!macro LookForJarvis
  StrCpy $Running 0
  ${If} ${FileExists} "${PYTHON}"
    ClearErrors
    FileOpen $0 "${PYTHON}" a
    ${If} ${Errors}
      StrCpy $Running 1
    ${Else}
      FileClose $0
    ${EndIf}
  ${EndIf}
!macroend

!macro AskJarvisToQuit
  FindWindow $0 "JarvisBackground" "JarvisBackground-47821"
  ${If} $0 <> 0
    SendMessage $0 ${QUIT_FOR_SETUP} 0 0 /TIMEOUT=2000
  ${EndIf}
  FindWindow $0 "JarvisBackground" "JarvisSentinel-47821" ; it waits for the name while Jarvis is closed
  ${If} $0 <> 0
    SendMessage $0 ${QUIT_FOR_SETUP} 0 0 /TIMEOUT=2000
  ${EndIf}
!macroend

Function .onInit
  StrCpy $Update 0
  StrCpy $Hidden ""
  ${GetParameters} $1
  ClearErrors
  ${GetOptions} $1 "/UPDATE" $0
  ${IfNot} ${Errors}
    StrCpy $Update 1
  ${EndIf}
  ClearErrors
  ${GetOptions} $1 "/HIDDEN" $0
  ${IfNot} ${Errors}
    StrCpy $Hidden " --background"
  ${EndIf}

  ${If} ${FileExists} "$INSTDIR\pyproject.toml"
    StrCpy $Title "Update Jarvis to ${VERSION}"
    StrCpy $Intro "Jarvis is already on this computer. This brings it up to date.$\r$\n$\r$\nYour settings and conversations stay. The files that are replaced are kept in a folder beside Jarvis.$\r$\n$\r$\nNew Python packages, if this version needs any, are downloaded from pypi.org.$\r$\n$\r$\n$INSTDIR"
    StrCpy $Done "Jarvis is up to date. Your settings and conversations are where they were."
  ${Else}
    StrCpy $Title "Welcome to Jarvis"
    StrCpy $Intro "This installs Jarvis ${VERSION} for you. No administrator password is needed.$\r$\n$\r$\nIt downloads Python and its packages from astral.sh, github.com and pypi.org: about 3 GB, once. That takes several minutes.$\r$\n$\r$\nFor answers, Jarvis also needs Ollama (ollama.com) with a model, or a key of a model provider.$\r$\n$\r$\n$INSTDIR"
    StrCpy $Done "You find Jarvis in the Start menu and on the desktop. The first start helps you to set it up."
  ${EndIf}
FunctionEnd

Function SkipWhenUpdating
  ${If} $Update = 1
    Abort
  ${EndIf}
FunctionEnd

Function AskToClose
  !insertmacro LookForJarvis
  ${If} $Running = 1
    MessageBox MB_OKCANCEL|MB_ICONQUESTION "Jarvis is running. It has to close for the update.$\r$\n$\r$\nClose it now?" /SD IDOK IDOK +2
    Abort
  ${EndIf}
FunctionEnd

Section "Jarvis"
  ; While this exists a second setup steps back, and Jarvis does not start from half of its files.
  System::Call 'kernel32::CreateMutexW(p 0, i 0, w "JarvisSetup") p .s ?e'
  Pop $0
  Pop $Mutex
  ${If} $0 = 183
    MessageBox MB_OK|MB_ICONINFORMATION "Another setup of Jarvis is still at work." /SD IDOK
    Abort "Another setup of Jarvis is still at work."
  ${EndIf}

  SetDetailsPrint textonly
  DetailPrint "Unpacking…"
  SetDetailsPrint none
  SetOutPath "$PLUGINSDIR\new\app"
  File /r "${APP}/*"
  SetOutPath "$TEMP"
  SetDetailsPrint both

  !insertmacro LookForJarvis
  ${If} $Running = 1
    DetailPrint "Closing Jarvis…"
    !insertmacro AskJarvisToQuit
  ${EndIf}

  ; Nobody knows how long the packages take, so the bar shows only that something happens.
  FindWindow $1 "#32770" "" $HWNDPARENT
  GetDlgItem $1 $1 1004
  System::Call 'user32::GetWindowLongW(p r1, i -16) i .r2'
  IntOp $2 $2 | 8
  System::Call 'user32::SetWindowLongW(p r1, i -16, i r2)'
  SendMessage $1 0x40A 1 30

  ${If} ${FileExists} "$INSTDIR\pyproject.toml"
    DetailPrint "Updating Jarvis…"
  ${Else}
    DetailPrint "Getting Python and its packages. This takes several minutes…"
  ${EndIf}
  ; This setup is a 32-bit program. "sysnative" is the way from there to the real PowerShell.
  StrCpy $3 "$WINDIR\sysnative\WindowsPowerShell\v1.0\powershell.exe"
  ${IfNot} ${FileExists} "$3"
    StrCpy $3 "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe"
  ${EndIf}
  nsExec::ExecToLog '"$3" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$PLUGINSDIR\new\app\install\Update-Jarvis.ps1" -Target "$INSTDIR" -Quiet'
  Pop $0
  SendMessage $1 0x40A 0 0
  ${If} $0 != 0
    StrCpy $2 ""
    ClearErrors
    FileOpen $4 "$PLUGINSDIR\new\problem.txt" r
    ${IfNot} ${Errors}
      FileReadUTF16LE $4 $2
      FileClose $4
    ${EndIf}
    ${If} $2 == ""
      StrCpy $2 "Something went wrong ($0). Press “Show details” to see more."
    ${EndIf}
    System::Call 'kernel32::CloseHandle(p $Mutex)'
    MessageBox MB_OK|MB_ICONEXCLAMATION "$2" /SD IDOK
    Abort "Jarvis was not installed."
  ${EndIf}

  SetOutPath "$INSTDIR"
  WriteUninstaller "$INSTDIR\Uninstall Jarvis.exe"
  WriteRegStr HKCU "${ENTRY}" "DisplayName" "Jarvis"
  WriteRegStr HKCU "${ENTRY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${ENTRY}" "DisplayIcon" "$INSTDIR\assets\logo.ico"
  WriteRegStr HKCU "${ENTRY}" "Publisher" "Jarvis"
  WriteRegStr HKCU "${ENTRY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${ENTRY}" "UninstallString" '"$INSTDIR\Uninstall Jarvis.exe"'
  WriteRegDWORD HKCU "${ENTRY}" "NoModify" 1
  WriteRegDWORD HKCU "${ENTRY}" "NoRepair" 1
  ${If} $Update = 0 ; an icon that the user has removed does not come back with every update
    CreateShortcut "$SMPROGRAMS\Jarvis.lnk" "${PYTHON}" "-m jarvis" "$INSTDIR\assets\logo.ico"
    CreateShortcut "$DESKTOP\Jarvis.lnk" "${PYTHON}" "-m jarvis" "$INSTDIR\assets\logo.ico"
  ${EndIf}
  System::Call 'kernel32::CloseHandle(p $Mutex)'
SectionEnd

Function Start
  ${If} ${FileExists} "${PYTHON}"
    SetOutPath "$INSTDIR"
    Exec '"${PYTHON}" -m jarvis$Hidden'
  ${EndIf}
FunctionEnd

Function .onInstSuccess
  ${If} $Update = 1
    Call Start
  ${EndIf}
FunctionEnd

Function .onInstFailed ; the user had a Jarvis, so it comes back
  ${If} $Update = 1
    Call Start
  ${EndIf}
FunctionEnd

Section "un.Jarvis"
  SectionIn RO
  !insertmacro LookForJarvis
  ${If} $Running = 1
    MessageBox MB_OKCANCEL|MB_ICONQUESTION "Jarvis is running. Close it now?" /SD IDOK IDOK +2
    Abort "Nothing was removed."
    DetailPrint "Closing Jarvis…"
    !insertmacro AskJarvisToQuit
    ${For} $5 1 25
      !insertmacro LookForJarvis
      ${If} $Running = 0
        ${Break}
      ${EndIf}
      Sleep 1000
    ${Next}
    ${If} $Running = 1
      MessageBox MB_OK|MB_ICONEXCLAMATION "Jarvis could not be closed. Quit it with a right-click on its icon near the clock, then start this again." /SD IDOK
      Abort "Nothing was removed."
    ${EndIf}
  ${EndIf}

  SetOutPath "$TEMP"
  DetailPrint "Removing Jarvis…"
  SetDetailsPrint none
  ${IfNot} ${FileExists} "$INSTDIR\.git\*.*" ; in a project folder the files are somebody's work
    !include "${REMOVE}" ; the files of this version by name: whatever else is in the folder is the user's own
  ${EndIf}
  RMDir /r "$INSTDIR\.venv"
  RMDir /r "$INSTDIR\.tools"
  RMDir /r "$INSTDIR\.cache\uv"
  RMDir "$INSTDIR\.cache"
  RMDir /r "$INSTDIR\data\update"
  Delete "$INSTDIR\Jarvis.lnk"
  Delete "$INSTDIR\Uninstall Jarvis.exe"

  ReadRegStr $0 HKCU "${ENTRY}" "InstallLocation"
  ${If} $0 == $INSTDIR ; another Jarvis on this computer keeps its icons
    Delete "$SMPROGRAMS\Jarvis.lnk"
    Delete "$DESKTOP\Jarvis.lnk"
    DeleteRegKey HKCU "${ENTRY}"
  ${EndIf}
  ReadRegStr $0 HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "Jarvis"
  StrLen $1 '"$INSTDIR\'
  StrCpy $0 $0 $1
  ${If} $0 == '"$INSTDIR\'
    DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "Jarvis"
  ${EndIf}
  RMDir "$INSTDIR" ; only when it is empty
  SetDetailsPrint both
SectionEnd

Section /o "un.My settings and conversations"
  RMDir /r "$INSTDIR\data"
  RMDir "$INSTDIR"
SectionEnd
