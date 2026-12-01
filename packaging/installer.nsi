Unicode true
RequestExecutionLevel user
Name "GameCode"
!ifndef STAGE
  !error "Pass the absolute distribution directory as STAGE."
!endif
!ifndef OUTPUT
  !error "Pass the absolute installer path as OUTPUT."
!endif
OutFile "${OUTPUT}"
InstallDir "$LOCALAPPDATA\Programs\GameCode"
InstallDirRegKey HKCU "Software\GameCode" "InstallDir"
SetCompressor /SOLID lzma
ShowInstDetails show
ShowUninstDetails show

Page license
LicenseData "${STAGE}/ASSESSMENT-LICENSE.txt"
Page instfiles
UninstPage uninstConfirm
UninstPage instfiles

Section "GameCode"
  StrCpy $INSTDIR "$LOCALAPPDATA\Programs\GameCode"
  SetOutPath "$INSTDIR\app"
  File /r "${STAGE}/*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "Software\GameCode" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\GameCode" "DisplayName" "GameCode"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\GameCode" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\GameCode" "DisplayVersion" "0.1.0"
  CreateDirectory "$SMPROGRAMS\GameCode"
  SetOutPath "$DOCUMENTS"
  !ifdef EMBEDDED_PYTHON
    CreateShortcut "$SMPROGRAMS\GameCode\GameCode.lnk" "$INSTDIR\app\python.exe" "-m gamecode"
    IfSilent skipActivation
    ExecWait '"$INSTDIR\app\python.exe" -m gamecode --activate' $0
  !else
    CreateShortcut "$SMPROGRAMS\GameCode\GameCode.lnk" "$INSTDIR\app\GameCode.exe"
    CreateShortcut "$SMPROGRAMS\GameCode\GameCode Desktop.lnk" "$INSTDIR\app\GameCode.exe" "--gui"
    IfSilent skipActivation
    ExecWait '"$INSTDIR\app\GameCode.exe" --activate' $0
  !endif
  StrCmp $0 "0" skipActivation
  MessageBox MB_ICONEXCLAMATION "Workspace activation failed. Start GameCode with --activate to retry."
  skipActivation:
  CreateShortcut "$SMPROGRAMS\GameCode\Uninstall GameCode.lnk" "$INSTDIR\Uninstall.exe"
SectionEnd

Function un.onInit
  ReadRegStr $0 HKCU "Software\GameCode" "InstallDir"
  StrCpy $INSTDIR "$LOCALAPPDATA\Programs\GameCode"
  StrCmp $0 "$INSTDIR" 0 missing
  IfFileExists "$INSTDIR\app\gamecode-engine.exe" installed
  missing:
  MessageBox MB_ICONINFORMATION "GameCode is not installed for this user."
  Abort
  installed:
FunctionEnd

Section "Uninstall"
  RMDir /r "$SMPROGRAMS\GameCode"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\GameCode"
  DeleteRegKey HKCU "Software\GameCode"
  RMDir /r "$LOCALAPPDATA\GameCode"
  RMDir /r "$INSTDIR\app"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
