@echo off
rem Starts Creator OS and the studio together. start.cmd -Phone also opens it to your phone.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-all.ps1" %*
if errorlevel 1 pause
