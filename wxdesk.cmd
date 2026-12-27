@echo off
setlocal
"%~dp0.venv\Scripts\python.exe" -I -X utf8 "%~dp0launch.py" %*
exit /b %errorlevel%
