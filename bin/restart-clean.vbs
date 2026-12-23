' ============================================================
'  ZCode clean restart helper
'
'  Removes the leftover cmd console window created by install.cmd.
'
'  Why this is needed: install.cmd used "start" to launch ZCode, so ZCode
'  inherited that cmd console window. Closing the window kills every process
'  attached to it (including ZCode), so ZCode has to be quit and restarted
'  from explorer.exe instead - explorer has no console, so ZCode will not
'  get a black console window again.
'
'  Run via wscript so this script itself creates no window.
' ============================================================

Option Explicit

Dim shell, fso, exePath, candidates, i, probe, logPath, logf
Dim done

Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

logPath = fso.GetSpecialFolder(2) & "\zcode-clean-restart.log"
Set logf = fso.OpenTextFile(logPath, 2, True)

Sub Log(msg)
    On Error Resume Next
    logf.WriteLine Now & "  " & msg
    logf.Flush
End Sub

Log "=== clean restart started ==="

' ---- locate ZCode.exe ----
' Prefer asking inject_windows.py (it knows registry / shortcuts / all drives).
' Fall back to the usual locations if that fails.
exePath = ResolveExeFromTool()
If exePath = "" Then exePath = ResolveExeFromCandidates()

If exePath = "" Then
    Log "ERROR: ZCode.exe not found"
    logf.Close
    MsgBox "ZCode.exe not found. Please start ZCode from the Start Menu.", 48, "ZCode restart"
    WScript.Quit 1
End If
Log "ZCode.exe = " & exePath

' ---- 1) ask ZCode to exit gracefully ----
On Error Resume Next
shell.Run "taskkill /im ZCode.exe", 0, True
WScript.Sleep 5000
Log "graceful taskkill issued"

' ---- 2) force-kill anything left ----
done = False
For i = 1 To 12
    probe = shell.Run("cmd /c tasklist /fi ""imagename eq ZCode.exe"" /nh | find /i ""ZCode.exe"" >nul", 0, True)
    If probe <> 0 Then
        Log "all ZCode processes gone (attempt " & i & ")"
        done = True
        Exit For
    End If
    shell.Run "taskkill /im ZCode.exe /f", 0, True
    Log "force taskkill attempt " & i
    WScript.Sleep 1500
Next

If Not done Then
    Log "WARNING: ZCode still running after force-kill loop"
End If
WScript.Sleep 1500

' ---- 3) close the orphaned installer console(s) ----
' Match by command line (the window title was rewritten by ZCode's runtime host,
' so title matching is unreliable). Safe now that ZCode has exited.
shell.Run "powershell -NoProfile -WindowStyle Hidden -Command ""Get-CimInstance Win32_Process -Filter \""Name='cmd.exe'\"" | Where-Object { $_.CommandLine -like '*install.cmd*' -or $_.CommandLine -like '*rollback.cmd*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }""", 0, True
Log "leftover installer cmd windows closed"
WScript.Sleep 1000

' ---- 4) relaunch from explorer: no console attached ----
shell.Run "explorer.exe """ & exePath & """", 0, False
Log "ZCode relaunched via explorer (no console)"
Log "=== clean restart finished ==="
logf.Close

MsgBox "ZCode has been restarted with no console window." & vbCrLf & vbCrLf & _
       "Log: " & logPath, 64, "ZCode restart complete"

WScript.Quit 0


' ============================================================
'  Helpers
' ============================================================

' Ask inject_windows.py for the exe path. It handles registry entries,
' start-menu shortcuts and non-system drives, which static lists miss.
Function ResolveExeFromTool()
    Dim dir, toolPath, pyPath, tmpOut, cmd, f
    ResolveExeFromTool = ""

    dir = fso.GetParentFolderName(WScript.ScriptFullName)
    toolPath = fso.GetParentFolderName(dir) & "\inject_windows.py"
    If Not fso.FileExists(toolPath) Then Exit Function

    pyPath = FindPython()
    If pyPath = "" Then Exit Function

    tmpOut = fso.GetSpecialFolder(2) & "\zcode_exe_probe.txt"
    cmd = """" & pyPath & """ -I """ & toolPath & """ --print-exe > """ & tmpOut & """ 2>nul"
    On Error Resume Next
    shell.Run "cmd /c " & cmd, 0, True
    If Err.Number <> 0 Then
        Err.Clear
        On Error GoTo 0
        Exit Function
    End If
    On Error GoTo 0

    If fso.FileExists(tmpOut) Then
        Set f = fso.OpenTextFile(tmpOut, 1)
        If Not f.AtEndOfStream Then ResolveExeFromTool = Trim(f.ReadLine())
        f.Close
        fso.DeleteFile tmpOut, True
    End If

    If ResolveExeFromTool <> "" Then
        If Not fso.FileExists(ResolveExeFromTool) Then ResolveExeFromTool = ""
    End If
End Function

' Same lookup order as bin\_env.cmd. The Microsoft Store python alias is a
' 0-byte stub that fails at runtime, so each candidate must actually run.
Function FindPython()
    Dim p
    FindPython = ""

    p = shell.ExpandEnvironmentStrings("%USERPROFILE%") & "\.zcode\preinstalled-tools\production\bin\zcode-python.exe"
    If fso.FileExists(p) Then
        FindPython = p
        Exit Function
    End If

    If RunQuiet("where py") = 0 Then
        If RunQuiet("py -c ""import sys""") = 0 Then
            FindPython = "py"
            Exit Function
        End If
    End If

    If RunQuiet("where python") = 0 Then
        If RunQuiet("python -c ""import sys""") = 0 Then
            FindPython = "python"
        End If
    End If
End Function

Function RunQuiet(cmd)
    On Error Resume Next
    RunQuiet = shell.Run("cmd /c " & cmd & " >nul 2>&1", 0, True)
    If Err.Number <> 0 Then
        Err.Clear
        RunQuiet = 1
    End If
    On Error GoTo 0
End Function

Function ResolveExeFromCandidates()
    Dim candidates, idx
    candidates = Array( _
        shell.ExpandEnvironmentStrings("%ProgramFiles%") & "\ZCode\ZCode.exe", _
        shell.ExpandEnvironmentStrings("%ProgramFiles(x86)%") & "\ZCode\ZCode.exe", _
        shell.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\Programs\ZCode\ZCode.exe" _
    )
    ResolveExeFromCandidates = ""
    For idx = 0 To UBound(candidates)
        If fso.FileExists(candidates(idx)) Then
            ResolveExeFromCandidates = candidates(idx)
            Exit Function
        End If
    Next
End Function
