#!/bin/bash
# Build Renovault.app and Renovault-macOS.zip for macOS distribution.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
OUT_DIR="${1:-$PROJECT_ROOT/dist}"

cd "$PROJECT_ROOT"

APP_VERSION=$(uv run python -c "
import ast, pathlib
tree = ast.parse(pathlib.Path('core/settings.py').read_text(encoding='utf-8'))
for node in tree.body:
    if isinstance(node, ast.Assign):
        for target in node.targets:
            if getattr(target, 'id', None) == 'APP_VERSION':
                print(ast.literal_eval(node.value))
")

APP_DIR="$OUT_DIR/Renovault.app"
CONTENTS_DIR="$APP_DIR/Contents"
MACOS_DIR="$CONTENTS_DIR/MacOS"
RESOURCES_DIR="$CONTENTS_DIR/Resources"
BUNDLED_APP_DIR="$RESOURCES_DIR/app"

rm -rf "$APP_DIR" "$OUT_DIR/Renovault-macOS.zip"
mkdir -p "$MACOS_DIR" "$BUNDLED_APP_DIR"

# 1. Generate AppIcon.icns
TMP_ICON_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_ICON_DIR"' EXIT

BASE_PNG="$TMP_ICON_DIR/icon_1024.png"
ICONSET_DIR="$TMP_ICON_DIR/AppIcon.iconset"
mkdir -p "$ICONSET_DIR"

uv run python "$SCRIPT_DIR/generate_icon.py" "$BASE_PNG"
for sz in 16 32 128 256 512; do
    sips -z "$sz" "$sz" "$BASE_PNG" --out "$ICONSET_DIR/icon_${sz}x${sz}.png" >/dev/null
    dbl=$((sz * 2))
    sips -z "$dbl" "$dbl" "$BASE_PNG" --out "$ICONSET_DIR/icon_${sz}x${sz}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET_DIR" -o "$RESOURCES_DIR/AppIcon.icns"

# 2. Write Info.plist
cat > "$CONTENTS_DIR/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key>
    <string>Renovault</string>
    <key>CFBundleDisplayName</key>
    <string>Renovault</string>
    <key>CFBundleIdentifier</key>
    <string>com.webbo.renovault</string>
    <key>CFBundleVersion</key>
    <string>${APP_VERSION}</string>
    <key>CFBundleShortVersionString</key>
    <string>${APP_VERSION}</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleExecutable</key>
    <string>Renovault</string>
    <key>CFBundleIconFile</key>
    <string>AppIcon</string>
    <key>LSMinimumSystemVersion</key>
    <string>13.0</string>
    <key>NSHighResolutionCapable</key>
    <true/>
</dict>
</plist>
PLIST

# 3. Copy runtime files into Contents/Resources/app
rsync -a \
    --exclude='__pycache__' \
    --exclude='*.pyc' \
    --exclude='test_*.py' \
    --exclude='*_test.py' \
    core templates static src "$BUNDLED_APP_DIR/"

cp manage.py desktop_app.py pyproject.toml uv.lock .python-version "$BUNDLED_APP_DIR/"

# 4. Write executable launcher
cat > "$MACOS_DIR/Renovault" <<'LAUNCHER'
#!/bin/bash
set -euo pipefail

APP_BUNDLE="$(cd "$(dirname "$0")/../.." && pwd)"
APP_DIR="$APP_BUNDLE/Contents/Resources/app"

export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
export RENOVAULT_DATA_DIR="$HOME/.renovault"
export UV_PROJECT_ENVIRONMENT="$RENOVAULT_DATA_DIR/.venv"
export RENOVAULT_APP_BUNDLE="$APP_BUNDLE"

mkdir -p "$RENOVAULT_DATA_DIR/media"
LOG_FILE="$RENOVAULT_DATA_DIR/renovault.log"

cd "$APP_DIR"

if ! command -v uv &>/dev/null; then
    osascript -e 'display notification "Installazione di uv in corso..." with title "Renovault"' || true
    curl -LsSf https://astral.sh/uv/install.sh | sh >> "$LOG_FILE" 2>&1
fi

LOCK_HASH="$(shasum -a 256 uv.lock | awk '{print $1}')"
HASH_FILE="$RENOVAULT_DATA_DIR/.uv_lock_hash"
PREV_HASH=""
if [ -f "$HASH_FILE" ]; then
    PREV_HASH="$(cat "$HASH_FILE")"
fi

if [ ! -d "$UV_PROJECT_ENVIRONMENT" ] || [ "$LOCK_HASH" != "$PREV_HASH" ]; then
    osascript -e 'display notification "Configurazione o aggiornamento dipendenze in corso..." with title "Renovault"' || true
    uv sync --no-dev --quiet >> "$LOG_FILE" 2>&1
    uv run --no-dev python manage.py migrate --noinput >> "$LOG_FILE" 2>&1
    uv run --no-dev python manage.py tailwind build >> "$LOG_FILE" 2>&1
    echo "$LOCK_HASH" > "$HASH_FILE"
fi

exec uv run --no-dev python desktop_app.py >> "$LOG_FILE" 2>&1
LAUNCHER

chmod +x "$MACOS_DIR/Renovault"

# 5. Create distributable zip for GitHub Releases
mkdir -p "$OUT_DIR"
ditto -c -k --sequesterRsrc --keepParent "$APP_DIR" "$OUT_DIR/Renovault-macOS.zip"

echo "Built: $APP_DIR"
echo "Archive: $OUT_DIR/Renovault-macOS.zip"
