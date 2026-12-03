@echo off
REM ---------------------------------------------------------------------------
REM Sestavi samostatny scanner.exe (bez Pythonu na cilovem stroji).
REM
REM Vystup lezi v dist\scanner\scanner.exe a da se spustit i pres run_scanner.bat.
REM Na cilovy stroj se kopiruje CELA slozka dist\scanner\, ne jen .exe.
REM
REM ZAMERNE --onedir, ne --onefile:
REM   --onefile se pri kazdem startu rozbaluje do %TEMP% - start je pak o
REM   nekolik sekund pomalejsi a antivirus to cti casteji jako podezrele.
REM   --onedir ma vedle .exe knihovny a startuje hned.
REM
REM Vysledek se musi overit jedním pokusnym spustením: reproducer glsfix
REM   není součást build a odhalí se jen spuštěním.
REM ---------------------------------------------------------------------------
setlocal
REM Skript stoji v koreni projektu, do ktereho se prejde (cesty nezávisí na volajícím).
cd /d "%~dp0"

REM --- Kontrola Pythonu ------------------------------------------------------
REM Bez Pythonu se buildovat neda; venv projektu je preferovana varianta.
if exist "%~dp0.venv\Scripts\python.exe" (
    REM Venv existuje, bude se pouzivat i pro build (pyinstaller se do nej instaluje).
    set "PYEXE=%~dp0.venv\Scripts\python.exe"
) else (
    REM Venv neni: zkusime systemovy launcher.
    py -3 -c "import sys" >nul 2>nul
    if errorlevel 1 (
        echo Chyba: chybi Python pro build. 1>&2
        echo Vytvor venv: py -3 -m venv .venv ^&^& .venv\Scripts\pip install -r requirements.txt 1>&2
        endlocal & exit /b 2
    )
    set "PYEXE=py -3"
)

REM --- Kontrola PyInstalleru -------------------------------------------------
REM PyInstaller musi byt v danem interpretu; bez nej se hlasi jak ho doplnit.
%PYEXE% -c "import PyInstaller" >nul 2>nul
if errorlevel 1 (
    REM Chybi: presna rada, vcetne poznamky, ze je volitelny jen pro build.
    echo Chyba: chybi PyInstaller v %PYEXE%. 1>&2
    echo Doplň ho: %PYEXE% -m pip install pyinstaller 1>&2
    echo ^(V requirements.txt je jen zakomentovany, hra ho pro beh nepotrebuje.^) 1>&2
    endlocal & exit /b 2
)

REM --- Sestaveni -------------------------------------------------------------
REM scanner musi byt spustitelny jako modul (-m scanner), proto se bali jako __main__.
REM README a vypisy ven jdou z bytecode, aby se do .exe nedostaly zbytky z projektu.
echo Sestavuji scanner.exe (to muze trvat minutu)...
%PYEXE% -m PyInstaller ^
    --noconfirm ^
    --clean ^
    --onedir ^
    --console ^
    --name scanner ^
    --distpath dist ^
    --workpath build\scanner ^
    --specpath build ^
    scanner\__main__.py

REM Nepovedeny build se ohlasí a skonci kodem 1.
if errorlevel 1 (
    echo Chyba: sestaveni selhalo, podrobnosti jsou vys vys. 1>&2
    endlocal & exit /b 1
)

REM --- Vysledek --------------------------------------------------------------
REM Cesta k hotovemu .exe a upozorneni, ze cilovy stroj potrebuje celou slozku.
echo.
echo Hotovo: %~dp0dist\scanner\scanner.exe
echo Na cilovy stroj kopiruj celou slozku dist\scanner\, ne jen samotny scanner.exe.
echo.
REM Pokusny beh se pouze ohlasí: overuje se samostatne, protoze .exe neni v projektu.
echo Over vysledek jednim pokusnym beh: dist\scanner\scanner.exe --help

REM Uklid lokalniho prostredi a uspech.
endlocal & exit /b 0