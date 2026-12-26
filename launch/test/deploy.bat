@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0..\.."
rem Put a pushed branch on the TEST server (:8001):  launch\test\deploy.bat <branch>
rem Its code lives in its own folder next to this one (new_ccty_bangkok-test, a git worktree made on the first run),
rem so trying a branch never changes the code production restarts with. Data stays in instances\test.
if "%~1"=="" (
    echo usage: launch\test\deploy.bat ^<branch^>
    exit /b 2
)
if /i "%CD:~-5%"=="-test" (
    echo [ERROR] Run this from the production folder, not from the test one.
    exit /b 1
)
set "TEST=%CD%-test"
set "SHA="
git fetch origin "%~1" || exit /b 1
for /f %%s in ('git rev-parse FETCH_HEAD') do set "SHA=%%s"
if not defined SHA exit /b 1

if not exist "%TEST%\server.py" (
    git worktree add --detach "%TEST%" %SHA% || exit /b 1
)
rem Shared with production: packages, models, the instances folder (map tiles, test data) and logs for BKK Monitor
for %%d in (.venv weights instances launch\logs) do (
    if not exist "%%d" mkdir "%%d"
    if not exist "%TEST%\%%d" mklink /J "%TEST%\%%d" "%CD%\%%d" || exit /b 1
)
git -C "%TEST%" checkout --detach %SHA% || exit /b 1
if exist ".env" copy /Y ".env" "%TEST%\.env" >nul

.venv\Scripts\python.exe launch\publish_web.py "%TEST%" "%TEST%\instances\test" || exit /b 1
call launch\test\restart.bat
