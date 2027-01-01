@echo off
rem Starts Solar Energy Studio. The implementation is scripts\windows\start.ps1.
rem PowerShell runs in its own window and this batch ends at once, so that Ctrl+C stops the app without
rem cmd.exe asking "Terminate batch job (Y/N)?". start.ps1 keeps the window open when startup fails.
rem Do not use "start /b": it disables Ctrl+C for PowerShell and the app it starts.
if not exist "%~dp0scripts\windows\start.ps1" (
  echo scripts\windows\start.ps1 was not found. Run start.cmd in the folder of Solar Energy Studio.
  pause
  exit /b 1
)
start "Solar Energy Studio" powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\start.ps1" %*
