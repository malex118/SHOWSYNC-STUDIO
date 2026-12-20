@echo off
title PJ SHOWSYNC STUDIO v2.0
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (set PY=py -3) else (set PY=python)
%PY% pj_showsync_studio.py
if errorlevel 1 pause
