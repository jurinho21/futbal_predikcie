@echo off
rem Stiahne vysledky len pre ligy s cakajucimi tipmi, vyhodnoti ich a obnovi stranku.
cd /d "%~dp0"
set PY=python
where py >nul 2>nul && set PY=py -3
%PY% -m tools.vyhodnot
pause
