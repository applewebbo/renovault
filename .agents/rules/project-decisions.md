---
trigger: always_on
---

# Project Decisions (2026-12-10)

## Local Mac Distribution & Persistent Data
- Renovault runs locally on macOS via double-clickable `start.command` / `uninstall.command` scripts (modeled on `etrade_info`).
- User data (`db.sqlite3`, `media/` uploads, `secret_key`, and Google credentials) must live outside the repository in `RENOVAULT_DATA_DIR` (`$HOME/.renovault` when launched via `start.command`) so app updates never overwrite the database or uploaded documents.

## Google Sheets Sync
- **Direction:** One-way (`App -> Google Sheet`). Local SQLite is the single source of truth; the Google Sheet is a shareable read-only mirror.
- **Authentication:** Google Service Account JSON file stored in `RENOVAULT_DATA_DIR` and configured in `/impostazioni/` alongside the target Spreadsheet ID/URL.
- **Trigger:** Automatic sync after data changes (non-blocking / safe fallback when offline or unconfigured) plus a manual "Sincronizza ora" button.
