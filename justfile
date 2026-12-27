set dotenv-load := true

default:
    @just --list

# Run the local development server with on-demand Tailwind CSS watcher
[group('development')]
@serve *args:
    DJANGO_DEBUG=True uv run python manage.py tailwind runserver {{args}}

# Run Renovault in a native pywebview desktop window
[group('development')]
@desktop:
    uv run python desktop_app.py

# Build macOS Renovault.app bundle and Renovault-macOS.zip
[group('release')]
@build-mac-app *args:
    bash scripts/build_macos_app.sh {{args}}

# Build Tailwind CSS once
[group('development')]
@tailwind-build:
    uv run python manage.py tailwind build

# Run fast tests with pytest
ftest *args:
    uv run pytest {{args}}

# Run release-only Playwright E2E smoke tests
test-e2e *args:
    DJANGO_ALLOW_ASYNC_UNSAFE=true uv run pytest tests/e2e -m e2e --no-cov -o "addopts=--strict-markers" --tb=short {{args}}

# Run Ruff linter and formatter check
lint:
    uv run ruff check .
    uv run ruff format --check .

# Auto-fix Ruff lint issues and format code
fmt:
    uv run ruff check --fix .
    uv run ruff format .

# Create database migrations
makemigrations *args:
    uv run python manage.py makemigrations {{args}}

# Apply database migrations
migrate *args:
    uv run python manage.py migrate {{args}}

# Apply database migrations on the persistent local app DB (~/.renovault) and rebuild CSS
migrate-local:
    RENOVAULT_DATA_DIR="$HOME/.renovault" uv run python manage.py migrate
    uv run python manage.py tailwind build

# Open Django shell
shell:
    uv run python manage.py shell
