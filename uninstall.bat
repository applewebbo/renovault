@echo off
REM Disinstalla Renovault su Windows — rimuove dati locali e ambiente virtuale
setlocal
cd /d "%~dp0"

echo === Disinstallazione Renovault ===
echo.

set "DATA_DIR=%USERPROFILE%\.renovault"
if exist "%DATA_DIR%" (
    set /p "RISPOSTA=Eliminare database, documenti e credenziali in %DATA_DIR%? [s/N] "
    if /i "%RISPOSTA%"=="s" (
        rmdir /s /q "%DATA_DIR%"
        echo Dati eliminati.
    ) else (
        echo Dati mantenuti.
    )
) else (
    echo Nessun dato trovato in %DATA_DIR%.
)

if exist ".venv" (
    set /p "RISPOSTA=Eliminare l'ambiente virtuale (.venv)? [s/N] "
    if /i "%RISPOSTA%"=="s" (
        rmdir /s /q ".venv"
        echo Ambiente virtuale eliminato.
    ) else (
        echo Ambiente virtuale mantenuto.
    )
)

echo.
echo Disinstallazione completata.
pause
