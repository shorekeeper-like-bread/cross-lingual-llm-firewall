@echo off
setlocal
chcp 65001 >nul
title Cai dat Tuong lua AI
pushd "%~dp0"
set "PY="
for %%V in (3.12 3.13 3.14) do if not defined PY py -%%V-64 -c "" >nul 2>nul && set "PY=py -%%V-64"
if not defined PY python -c "import sys; sys.exit(not ((3,12) <= sys.version_info[:2] <= (3,14)))" >nul 2>nul && set "PY=python"
if not defined PY goto nopython
%PY% -X utf8 tools\setup.py %*
set "CODE=%errorlevel%"
goto end
:nopython
echo Khong tim thay Python 64-bit tu 3.12 den 3.14.
echo Tai o https://www.python.org/downloads/windows/ va nho tich "Add python.exe to PATH" khi cai.
set "CODE=1"
:end
popd
if not defined XLFW_AUTO pause
exit /b %CODE%
