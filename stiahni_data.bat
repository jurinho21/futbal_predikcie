@echo off
rem Stiahne data odohranych zapasov. Tipy ani stranku nemeni. Zaznam: _zalohy\stiahni_data.log
cd /d "%~dp0"
set PY=python
where py >nul 2>nul && set PY=py -3
%PY% -m tools.stiahni_data
