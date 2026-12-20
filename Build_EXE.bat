@echo off
title Build PJ SHOWSYNC STUDIO EXE
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (set PY=py -3) else (set PY=python)
echo [1/3] Memasang dependensi dan PyInstaller...
%PY% -m pip install --upgrade pip
%PY% -m pip install -r requirements.txt pyinstaller
if errorlevel 1 goto fail
echo [2/3] Membuat satu file EXE...
%PY% -m PyInstaller --noconfirm --clean --onefile --windowed --name PJ_SHOWSYNC_STUDIO ^
  --hidden-import mido.backends.rtmidi --hidden-import rtmidi ^
  --collect-binaries _sounddevice_data --collect-binaries _soundfile_data ^
  --collect-submodules mido.backends --collect-all imageio_ffmpeg ^
  pj_showsync_studio.py
if errorlevel 1 goto fail
echo [3/3] Selesai.
echo File: %~dp0dist\PJ_SHOWSYNC_STUDIO.exe
pause
exit /b 0
:fail
echo.
echo Build gagal. Periksa pesan di atas.
pause
exit /b 1
