@echo off
"%~dp0runtime\python.exe" -I -B "%~dp0command-centre\command_centre.py"
if errorlevel 1 pause
