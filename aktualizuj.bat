@echo off
rem Stiahne vysledky, vyhodnoti tipy, zapise nove a otvori stranku.
cd /d "%~dp0"
set PY=python
where py >nul 2>nul && set PY=py -3
%PY% -m web.build --update --open
pause
