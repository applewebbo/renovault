# Renovault

Applicazione locale per gestire scadenze, documenti, spese condivise e detrazioni di ristrutturazione, con sincronizzazione opzionale verso Google Sheets.

## Installazione su macOS (utenti finali)

1. Scarica l'ultima versione di **`Renovault-macOS.zip`** dalla pagina [GitHub Releases](https://github.com/applewebbo/renovault/releases/latest).
2. Estrai l'archivio e trascina **`Renovault.app`** nella cartella **Applicazioni**.
3. **Al primissimo avvio** (app non firmata con certificato Apple Developer):
   * Fai **Tasto destro (o Ctrl+clic) su `Renovault.app` → Apri** e conferma **Apri** nella finestra di sistema (Gatekeeper).
   * Attendi qualche istante: al primo avvio l'app configura automaticamente `uv`, Python e le dipendenze necessarie (richiede connessione internet solo la prima volta).
4. Dal secondo avvio in poi puoi aprirla normalmente dal Dock, da Spotlight o da *Applicazioni*.

### Dove vengono salvati i dati
Tutti i dati personali restano separati dall'app, nella cartella **`~/.renovault`**:
* `db.sqlite3` — database locale
* `media/` — documenti e fatture caricati
* `secret_key` e `google_service_account.json` — configurazione locale
* `.venv/` — ambiente Python persistente

### Aggiornamenti
Quando viene pubblicata una nuova release su GitHub, `Renovault.app` mostra un banner in alto con il pulsante **Aggiorna e riavvia** per scaricare e installare l'aggiornamento automaticamente mantenendo intatti tutti i dati in `~/.renovault`.

---

## Sviluppo locale

Requisiti: [`uv`](https://docs.astral.sh/uv/) e [`just`](https://github.com/casey/just).

```bash
uv sync
just serve         # Server Django + watcher Tailwind CSS
just desktop       # Finestra desktop nativa (pywebview + waitress)
just ftest         # Test suite con pytest
just lint          # Controllo ruff (lint + format)
just build-mac-app # Genera dist/Renovault.app e dist/Renovault-macOS.zip
```
