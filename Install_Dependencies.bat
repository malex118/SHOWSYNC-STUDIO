@echo off
title Install PJ SHOWSYNC STUDIO v2.0
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (set PY=py -3) else (set PY=python)
%PY% --version
%PY% -m pip install --upgrade pip
%PY% -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo Instalasi gagal. Periksa Python 3.10+ dan koneksi internet.
  pause
  exit /b 1
)
echo.
echo Dependensi terpasang. Jalankan Run_PJ_SHOWSYNC.bat
pause
