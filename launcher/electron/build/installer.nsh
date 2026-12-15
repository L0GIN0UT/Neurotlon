; Extra step for the electron-builder NSIS installer.
;
; The launcher core, the sensor bridge and the games (all under resources\) keep running after
; the window is closed and lock their files, so an update hangs or fails. This macro replaces
; the stock check and stops only what belongs to THIS installation:
;   - every process whose exe lies under <INSTDIR>\resources\ (core, bridge, games);
;   - the main exe <INSTDIR>\<APP_EXECUTABLE_FILENAME> (exact path).
; Same-named programs from other folders are not touched (match by full path). The installer
; itself ($EXEPATH) and the parent of the PowerShell it starts are never stopped, so it does not
; kill itself when it runs from INSTDIR (the uninstaller does).
;
; The install path is passed through environment variables, never pasted into the command text,
; so a path with a quote, a space, a dollar sign or Cyrillic cannot break the script.
;
; Runs before files are copied (installer, INSTDIR is known) and before they are removed
; (uninstaller). Without PowerShell it falls back to closing the main exe by name (nsProcess,
; as the stock macro does); then core, bridge and games may stay running.
!macro customCheckAppRunning
  !insertmacro IS_POWERSHELL_AVAILABLE
  ${if} $IsPowerShellAvailable == 0
    System::Call 'Kernel32::SetEnvironmentVariable(t "NT_INSTDIR", t "$INSTDIR")i'
    System::Call 'Kernel32::SetEnvironmentVariable(t "NT_MAIN_EXE", t "$INSTDIR\${APP_EXECUTABLE_FILENAME}")i'
    System::Call 'Kernel32::SetEnvironmentVariable(t "NT_SELF", t "$EXEPATH")i'
    nsExec::Exec `"$PowerShellPath" -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "$$me = $$PID; $$parent = (Get-CimInstance Win32_Process -Filter ('ProcessId = ' + $$PID)).ParentProcessId; $$root = $$env:NT_INSTDIR.TrimEnd([char]92) + [char]92 + 'resources' + [char]92; Get-CimInstance Win32_Process | Where-Object { $$_.ExecutablePath -and $$_.ProcessId -ne $$me -and $$_.ProcessId -ne $$parent -and $$_.ExecutablePath -ne $$env:NT_SELF -and ($$_.ExecutablePath.StartsWith($$root, [StringComparison]::OrdinalIgnoreCase) -or $$_.ExecutablePath -ieq $$env:NT_MAIN_EXE) } | ForEach-Object { Stop-Process -Id $$_.ProcessId -Force -ErrorAction SilentlyContinue }"`
    Pop $0
  ${else}
    nsProcess::_KillProcess "${APP_EXECUTABLE_FILENAME}"
    Pop $0
  ${endIf}
  Sleep 1500
!macroend

; EEG on the darts stand comes from NeuroPlayPro over LSL. The build script embeds its installer
; (Inno Setup) by writing stage\neuroplay.nsh with NT_NEUROPLAY_SETUP (path) and
; NT_NEUROPLAY_VERSION (x.y.z.w); without that file the installer only says it is missing.
; It is unpacked to the temporary plugins folder, run silently and deleted, so nothing of it
; stays in the application folder, and uninstalling the stand does not touch NeuroPlayPro.
; A failure never stops the stand installation.
!define NT_NEUROPLAY_EXE "$PROGRAMFILES64\Neurobotics\NeuroPlayPro\NeuroPlayPro.exe"

!if /FileExists "${BUILD_RESOURCES_DIR}\..\stage\neuroplay.nsh"
  !include "${BUILD_RESOURCES_DIR}\..\stage\neuroplay.nsh"
  !include FileFunc.nsh
  !include WordFunc.nsh
!endif

!macro customInstall
  !ifdef NT_NEUROPLAY_SETUP
    IfFileExists "${NT_NEUROPLAY_EXE}" 0 nt_neuroplay_install
      ${GetFileVersion} "${NT_NEUROPLAY_EXE}" $0
      ; 2: the embedded version is newer than the installed one.
      ${VersionCompare} "$0" "${NT_NEUROPLAY_VERSION}" $1
      StrCmp $1 "2" 0 nt_neuroplay_done
    nt_neuroplay_install:
      DetailPrint "Устанавливается NeuroPlayPro"
      InitPluginsDir
      File "/oname=$PLUGINSDIR\NeuroPlayPro-Setup.exe" "${NT_NEUROPLAY_SETUP}"
      ClearErrors
      ExecWait '"$PLUGINSDIR\NeuroPlayPro-Setup.exe" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART' $0
      IfErrors 0 +2
        StrCpy $0 "не запустился"
      Delete "$PLUGINSDIR\NeuroPlayPro-Setup.exe"
      StrCmp $0 "0" 0 nt_neuroplay_failed
      IfFileExists "${NT_NEUROPLAY_EXE}" nt_neuroplay_done
    nt_neuroplay_failed:
      MessageBox MB_OK|MB_ICONEXCLAMATION "NeuroPlayPro не установилась (код: $0). Стенд установлен; для дартса поставьте программу вручную." /SD IDOK
    nt_neuroplay_done:
  !else
    IfFileExists "${NT_NEUROPLAY_EXE}" nt_neuroplay_done
      MessageBox MB_OK|MB_ICONINFORMATION "NeuroPlayPro не установлена, и в этом установщике её нет. Для стенда дартса поставьте программу вручную." /SD IDOK
    nt_neuroplay_done:
  !endif
!macroend
