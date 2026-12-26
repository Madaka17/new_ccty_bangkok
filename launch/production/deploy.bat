@echo off
chcp 65001 >nul
cd /d "%~dp0..\.."
rem Put origin/main on PRODUCTION (:8000) and ENVIRO (:5050). Stops before any restart when CI did not pass on that
rem commit or the web UI does not build. Run it on the PC itself, not over SSH: the servers must outlive the window.
rem Keep the next command on one line: the pull can replace this file, and cmd reads a batch file line by line.
.venv\Scripts\python.exe launch\production\pull_tested.py && .venv\Scripts\python.exe launch\publish_web.py . instances\production && (call launch\production\restart.bat & call launch\enviro\restart.bat & exit /b 0) || (echo [ERROR] Not deployed: production was not restarted. & pause & exit /b 1)
