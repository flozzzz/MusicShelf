@echo off
setlocal
chcp 65001 >nul
title MusicShelf
pushd "%~dp0" || exit /b 1
py -3 -I -c "import sys;sys.exit(not ((3,11)<=sys.version_info[:2]<=(3,14) and sys.maxsize>2**32))" >nul 2>&1
if not errorlevel 1 goto usepy
python -I -c "import sys;sys.exit(not ((3,11)<=sys.version_info[:2]<=(3,14) and sys.maxsize>2**32))" >nul 2>&1
if not errorlevel 1 goto usepython
echo Install Python 3.12 x64 from https://www.python.org/downloads/windows/
echo Select "Add python.exe to PATH", then open Start.bat again.
goto failed
:usepy
py -3 -I -X utf8 MusicShelf.py
goto done
:usepython
python -I -X utf8 MusicShelf.py
:done
if not errorlevel 1 goto finish
:failed
pause
:finish
popd
endlocal
