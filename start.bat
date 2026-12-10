@echo off
REM Avvia Renovault su Windows — doppio clic per lanciare l'app in locale
setlocal enabledelayedexpansion
cd /d "%~dp0"

REM ── 1. Verifica/installa uv ───────────────────────────────────────────────────
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
where uv >nul 2>&1
if errorlevel 1 (
    echo uv non trovato — installazione in corso...
    powershell -ExecutionPolicy ByPass -Command "irm https://astral.sh/uv/install.ps1 | iex"
    set "PATH=%USERPROFILE%\.local\bin;%PATH%"
)

for /f "delims=" %%v in ('uv --version') do set "UV_VER=%%v"
echo %UV_VER% trovato.

REM ── 2. Directory dati utente (sopravvive agli aggiornamenti) ──────────────────
set "RENOVAULT_DATA_DIR=%USERPROFILE%\.renovault"
if not exist "%RENOVAULT_DATA_DIR%\media" mkdir "%RENOVAULT_DATA_DIR%\media"

REM ── 3. Crea/aggiorna l'ambiente virtuale ──────────────────────────────────────
if not exist ".venv" (
    echo Prima configurazione: installazione dipendenze...
    uv sync
) else (
    uv sync --quiet
)

REM ── 4. Genera secret key univoca al primo avvio ───────────────────────────────
set "SECRET_KEY_FILE=%RENOVAULT_DATA_DIR%\secret_key"
if not exist "%SECRET_KEY_FILE%" (
    uv run python -c "import secrets; print(secrets.token_hex(50))" > "%SECRET_KEY_FILE%"
    echo Secret key generata.
)
set /p DJANGO_SECRET_KEY=<"%SECRET_KEY_FILE%"
set "DJANGO_DEBUG=True"

REM ── 5. Seleziona la prima porta libera a partire da 8000 ──────────────────────
for /f %%p in ('uv run python -c "import socket; print(next(p for p in range(8000, 8100) if socket.socket().connect_ex(('127.0.0.1', p)) != 0))"') do set "PORT=%%p"

REM ── 6. Migrazioni database e CSS (idempotente) ────────────────────────────────
uv run python manage.py migrate
uv run python manage.py tailwind build

REM ── 7. Apri una nuova finestra del browser e avvia il server ─────────────────
start "" /b cmd /c "timeout /t 2 /nobreak >nul && uv run python -m webbrowser -n http://127.0.0.1:%PORT%"

echo.
echo Renovault in esecuzione su http://127.0.0.1:%PORT%
echo   Dati persistenti in: %RENOVAULT_DATA_DIR%
echo   Per chiudere: Ctrl+C in questa finestra
echo.
uv run python manage.py runserver 127.0.0.1:%PORT%
