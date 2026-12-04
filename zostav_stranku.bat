@echo off
rem Zostavi stranku z ulozenych dat a kurzov (bez stahovania zapasov) a otvori ju.
cd /d "%~dp0"
set PY=python
where py >nul 2>nul && set PY=py -3
%PY% -m web.build --open
pause
