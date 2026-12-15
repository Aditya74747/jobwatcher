@echo off
rem Double-click to start watching. Put a shortcut to this file in your Startup folder
rem (Win+R, type shell:startup) to start it automatically when you log in.
cd /d "%~dp0"
title jobwatcher
uv run jobwatcher --log-file jobwatcher.log watch
pause
