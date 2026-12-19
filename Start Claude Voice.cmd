@echo off
rem Starts the Claude Voice desktop mascot without a console window.
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" -m claude_voice.app
