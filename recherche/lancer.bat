@echo off
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>nul && (py -3 recherche.py & goto :end)
where python >nul 2>nul && (python recherche.py & goto :end)
echo Python ما مثبتش. حمل Python من python.org/downloads وعلم على "Add Python to PATH" ثم عاود.
pause
:end
