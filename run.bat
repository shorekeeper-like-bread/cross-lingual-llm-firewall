@echo off
setlocal
chcp 65001 >nul
title Tuong lua AI da ngon ngu
pushd "%~dp0"
if exist ".venv\da-cai-xong" goto start
echo Chua cai dat xong, dang chay setup.bat truoc.
set "XLFW_AUTO=1"
call ".\setup.bat"
if errorlevel 1 goto failed
:start
".venv\Scripts\python.exe" -X utf8 -m app.main %*
if errorlevel 1 goto failed
popd
exit /b 0
:failed
popd
pause
exit /b 1
