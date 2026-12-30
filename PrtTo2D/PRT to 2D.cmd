@echo off
title PRT to 2D - close this window to stop the app
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1"
if errorlevel 1 pause
