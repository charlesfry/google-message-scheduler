# Adds "Google Message Scheduler" (with the bunny icon) to your Start Menu.
# Run from the project folder:  powershell -ExecutionPolicy Bypass -File .\add-to-start-menu.ps1
$here = $PSScriptRoot
$pythonw = Join-Path $here '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $pythonw)) { throw "Set up .venv first (see README): $pythonw not found" }

$lnk = Join-Path ([Environment]::GetFolderPath('Programs')) 'Google Message Scheduler.lnk'
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
$s.TargetPath = $pythonw          # pythonw: no console window
$s.Arguments = '"' + (Join-Path $here 'app.py') + '"'
$s.WorkingDirectory = $here
$s.IconLocation = (Join-Path $here 'bunny.ico') + ',0'
$s.Description = 'Queue scheduled Google Messages texts'
$s.Save()
"Added: $lnk"
