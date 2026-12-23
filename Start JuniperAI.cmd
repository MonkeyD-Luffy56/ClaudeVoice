@echo off
rem Starts JuniperAI (Juniper on your desktop, and her app with Ctrl+Alt+J) without a console window.
cd /d "%~dp0"
start "" ".venv\Scripts\pythonw.exe" -m claude_voice.app
