@echo off
REM ---------------------------------------------------------------------------
REM Spousti samostatny skener citlivych souboru (bez hry).
REM
REM Poradi, jak se hleda, cim sken spustit:
REM   1) venv projektu (.venv\Scripts\python.exe) - spravna cesta pro vyvoj
REM   2) systemovy vyber Pythonu (py -3), kdyz venv neni
REM   3) sestaveny scanner.exe v dist\ - pro stroje bez Pythonu
REM
REM Argumenty se predavaji dal beze zmeny, napr.:
REM   run_scanner.bat --max-files 200 C:\Users\me\Desktop
REM
REM Exit kody skeneru: 0 hotovo, 2 chyba, 3 uz bezi jiny sken, 130 preruseno.
REM Skript je predava dal, takze se da volat z planovace i z obalu.
REM ---------------------------------------------------------------------------

setlocal
REM Adresar tohoto skriptu = koren projektu, aby cesty nezáviselo na tom, odkud se vola.
set "PROJECT_DIR=%~dp0"
cd /d "%PROJECT_DIR%"

REM --- Volba interpretu ------------------------------------------------------
REM Nejprve venv projektu: v nem je pygame i vse ostatni a je to nejjistejsi volba.
if exist "%~dp0.venv\Scripts\python.exe" (
    REM Venv existuje, sken se spusti pres nej.
    "%~dp0.venv\Scripts\python.exe" -m scanner %*
    goto :done
)

REM Venv neni: zkusime systemovy py -3, ale jen kdyz je opravdu k dispozici.
where py >nul 2>nul
if %ERRORLEVEL%==0 (
    REM Python launcher je, spustime sken pres nej.
    py -3 -m scanner %*
    goto :done
)

REM Ani Python neni: posledni sance je sestaveny .exe (vznika pres build_scanner.bat).
if exist "%~dp0dist\scanner\scanner.exe" (
    REM Sestaveny sken je k dispozici, spoustime ho.
    "%~dp0dist\scanner\scanner.exe" %*
    goto :done
)

REM Nic z toho neni: srozumitelna chyba a kody 2 (stejne jako chyba argumentu).
echo Chyba: nenalezen Python ani sestaveny skener. 1>&2
echo Nainstaluj zavislosti a venv, nebo spust build_scanner.bat. 1>&2
set "EXITCODE=2"
goto :end

:done
REM Návratový kód skenu prevezme promenna, aby ho :end vratil pres stejnou hodnotu.
set "EXITCODE=%ERRORLEVEL%"

:end
REM Ukoncime lokalni prostredi a vratime kod skenu (0/2/3/130).
endlocal & exit /b %EXITCODE%