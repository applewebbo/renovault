#!/bin/bash
# Avvia Renovault — doppio clic per lanciare l'app in locale

set -e
cd "$(dirname "$0")"

# ── 1. Verifica/installa uv ────────────────────────────────────────────────────
export PATH="$HOME/.local/bin:$PATH"

if ! command -v uv &>/dev/null; then
    echo "uv non trovato — installazione in corso..."
    curl -LsSf https://astral.sh/uv/install.sh | sh
fi

echo "uv $(uv --version) trovato."

# ── 2. Directory dati utente (sopravvive agli aggiornamenti) ──────────────────
export RENOVAULT_DATA_DIR="$HOME/.renovault"
mkdir -p "$RENOVAULT_DATA_DIR/media"

# Genera secret key univoca al primo avvio; non sovrascrivere agli aggiornamenti
SECRET_KEY_FILE="$RENOVAULT_DATA_DIR/secret_key"
if [ ! -f "$SECRET_KEY_FILE" ]; then
    python3 -c "import secrets; print(secrets.token_hex(50))" > "$SECRET_KEY_FILE"
    chmod 600 "$SECRET_KEY_FILE"
    echo "✓ Secret key generata."
fi
export DJANGO_SECRET_KEY
DJANGO_SECRET_KEY="$(cat "$SECRET_KEY_FILE")"
export DJANGO_DEBUG=True

# ── 3. Crea/aggiorna l'ambiente virtuale ──────────────────────────────────────
if [ ! -d ".venv" ]; then
    echo "Prima configurazione: installazione dipendenze (può richiedere 1-2 minuti)..."
    uv sync
else
    uv sync --quiet
fi

# ── 4. Seleziona la prima porta libera a partire da 8000 ──────────────────────
PORT=$(uv run python -c "
import socket
for p in range(8000, 8100):
    with socket.socket() as s:
        if s.connect_ex(('127.0.0.1', p)) != 0:
            print(p)
            break
")

# ── 5. Migrazioni database e CSS (idempotente) ────────────────────────────────
uv run python manage.py migrate
uv run python manage.py tailwind build

# ── 6. Apri una nuova finestra dimensionata sul contenuto dopo 2 secondi ───────
(
    sleep 2
    URL="http://127.0.0.1:$PORT"
    DEFAULT_BROWSER=$(defaults read com.apple.LaunchServices/com.apple.launchservices.secure LSHandlers 2>/dev/null | awk '/LSHandlerURLScheme = https;/{found=1} found && /LSHandlerRoleAll/{gsub(/["; ]/, "", $3); print $3; exit}')
    case "$DEFAULT_BROWSER" in
        *chrome*)
            open -a "Google Chrome" --args --new-window --window-size=1120,860 "$URL"
            ;;
        *brave*)
            open -a "Brave Browser" --args --new-window --window-size=1120,860 "$URL"
            ;;
        *edgemac*|*edge*)
            open -a "Microsoft Edge" --args --new-window --window-size=1120,860 "$URL"
            ;;
        *firefox*)
            open -a "Firefox" --args -new-window "$URL" -width 1120 -height 860
            ;;
        *safari*|"")
            osascript -e "tell application \"Safari\" to make new document with properties {URL:\"$URL\"}" -e "tell application \"Safari\" to set bounds of front window to {100, 60, 1220, 920}" -e "tell application \"Safari\" to activate" 2>/dev/null || uv run python -m webbrowser -n "$URL"
            ;;
        *)
            uv run python -m webbrowser -n "$URL"
            ;;
    esac
) &

# ── 7. Avvia il server ────────────────────────────────────────────────────────
echo ""
echo "✓ Renovault in esecuzione su http://127.0.0.1:$PORT"
echo "  Dati persistenti in: $RENOVAULT_DATA_DIR"
echo "  Per chiudere: Cmd+C in questa finestra"
echo ""
uv run python manage.py runserver "127.0.0.1:$PORT"
