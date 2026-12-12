import json
import re
import threading
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import gspread
from django.conf import settings
from django.db import close_old_connections, transaction
from django.utils import timezone

from core.models import (
    Account,
    Deadline,
    DeductionRate,
    Expense,
    GoogleSyncSettings,
    Person,
    Supplier,
)
from core.services import calculate_expenses_summary, suggest_deduction_rate

TAB_SUMMARY = "📊 Riepilogo"
TAB_EXPENSES = "💶 Spese"
TAB_DEADLINES = "📅 Scadenze"
TAB_CONFIG = "⚙️ Configurazione"

TAB_ORDER = [TAB_SUMMARY, TAB_EXPENSES, TAB_DEADLINES, TAB_CONFIG]

_sync_lock = threading.Lock()

_SHEET_URL_RE = re.compile(r"/spreadsheets/d/([a-zA-Z0-9-_]+)")

# Architectural palette (RGB 0..1)
_SLATE_BLUE = {"red": 0.173, "green": 0.290, "blue": 0.431}
_TERRACOTTA = {"red": 0.722, "green": 0.290, "blue": 0.176}
_STONE_LIGHT = {"red": 0.973, "green": 0.969, "blue": 0.957}
_WHITE = {"red": 1.0, "green": 1.0, "blue": 1.0}
_INK = {"red": 0.133, "green": 0.129, "blue": 0.118}


def extract_spreadsheet_id(raw: str) -> str:
    """Extract Google Spreadsheet ID from a full URL or return stripped raw ID."""
    cleaned = raw.strip()
    if not cleaned:
        return ""
    match = _SHEET_URL_RE.search(cleaned)
    return match.group(1) if match else cleaned


def get_service_account_email() -> str:
    """Return client_email from stored Service Account JSON, or empty string."""
    path = settings.GOOGLE_CREDENTIALS_PATH
    if not path.exists():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return str(data.get("client_email", ""))
    except OSError, json.JSONDecodeError:
        return ""


def build_sheets_payload() -> dict[str, list[list[Any]]]:
    """Build tabular data for all 4 Google Sheets tabs."""
    summary = calculate_expenses_summary()
    expenses = list(
        Expense.objects.select_related(
            "paid_by", "deducted_by", "supplier", "payment_account"
        ).all()
    )
    rates_map = {(r.year, r.category): r.rate for r in DeductionRate.objects.all()}
    deadlines = list(Deadline.objects.all())
    people = list(Person.objects.all())
    accounts = list(Account.objects.all())
    suppliers = list(Supplier.objects.all())
    rates = list(DeductionRate.objects.all())

    # 1. Riepilogo tab (rows 1..N; supplier breakdown table starts at fixed row for pie chart)
    summary_rows: list[list[Any]] = [
        ["RENOVAULT — RIEPILOGO RISTRUTTURAZIONE", "", "", ""],
        ["Aggiornato il", timezone.localtime().strftime("%d/%m/%Y %H:%M"), "", ""],
        ["", "", "", ""],
        ["INDICATORI PRINCIPALI", "Valore", "Note", ""],
        ["Pagato (lordo)", float(summary["total_gross"]), "Spese effettivamente pagate", ""],
        [
            "Da pagare",
            float(summary["total_unpaid"]),
            f"{summary['unpaid_count']} fatture in attesa",
            "",
        ],
        ["Rimborso fiscale (10 anni)", float(summary["total_refund"]), "IRPEF recuperata", ""],
        ["Costo netto effettivo", float(summary["total_net"]), "Dopo detrazioni di legge", ""],
        ["Ristrutturazione (lordo)", float(summary["ristrutturazione_gross"]), "Cap 96.000 €", ""],
        ["Bonus Mobili (lordo)", float(summary["mobili_gross"]), "Cap 5.000 €", ""],
        ["", "", "", ""],
        ["COSTI PER FORNITORE", "Importo (€)", "Quota (%)", "N° Fatture"],
    ]
    # Supplier rows start at row 13 (0-based index 12)
    supplier_rows = summary["supplier_breakdown"]
    if supplier_rows:
        for item in supplier_rows:
            summary_rows.append(
                [
                    item["name"],
                    float(item["amount"]),
                    round(item["percentage"] / 100.0, 4),
                    item["count"],
                ]
            )
    else:
        summary_rows.append(["Nessuna spesa registrata", 0.0, 0.0, 0])

    summary_rows.append(["", "", "", ""])
    summary_rows.append(
        ["RIPARTIZIONE PERSONE", "Pagato diretto (€)", "Quota netta (€)", "Saldo (€)"]
    )
    for pb in summary["people_balances"]:
        summary_rows.append(
            [
                pb["person"].name,
                float(pb["direct_paid"]),
                float(pb["net_share"]),
                float(pb["balance"]),
            ]
        )
    for st in summary["settlements"]:
        summary_rows.append(
            [
                "Conguaglio",
                f"{st['from_person']} → {st['to_person']}",
                float(st["amount"]),
                "",
            ]
        )

    # 2. Spese tab
    expense_rows: list[list[Any]] = [
        [
            "Data fattura",
            "N° Fattura",
            "Fornitore",
            "Descrizione",
            "Categoria",
            "Aliquota %",
            "Stato",
            "Data pagamento",
            "Pagato da",
            "Detratta da",
            "Importo (€)",
        ]
    ]
    for exp in expenses:
        ref_date = exp.payment_date or exp.date
        eff_rate = rates_map.get(
            (ref_date.year, exp.category),
            suggest_deduction_rate(exp.category, ref_date),
        )
        expense_rows.append(
            [
                exp.date.strftime("%d/%m/%Y"),
                exp.invoice_number,
                exp.supplier.name if exp.supplier else "",
                exp.title,
                exp.get_category_display(),
                float(eff_rate),
                "Pagata" if exp.is_paid else "Da pagare",
                exp.payment_date.strftime("%d/%m/%Y") if exp.payment_date else "",
                exp.payer_label,
                exp.deduction_label,
                float(exp.amount),
            ]
        )

    # 3. Scadenze tab
    deadline_rows: list[list[Any]] = [
        ["Scadenza", "Titolo", "Categoria", "Importo (€)", "Stato", "Note"]
    ]
    for dl in deadlines:
        status = "Completata" if dl.is_completed else ("Scaduta" if dl.is_overdue else "Aperta")
        deadline_rows.append(
            [
                dl.due_date.strftime("%d/%m/%Y"),
                dl.title,
                dl.get_category_display(),
                float(dl.amount) if dl.amount is not None else "",
                status,
                dl.notes,
            ]
        )

    # 4. Configurazione tab
    config_rows: list[list[Any]] = [["Sezione", "Nome / Anno", "Dettaglio 1", "Dettaglio 2"]]
    for p in people:
        config_rows.append(["Persona", p.name, "", ""])
    for acc in accounts:
        config_rows.append(
            ["Conto", acc.name, acc.iban, "Condiviso" if acc.is_joint else "Personale"]
        )
    for sup in suppliers:
        config_rows.append(["Fornitore", sup.name, sup.vat_number, sup.iban])
    for r in rates:
        config_rows.append(["Aliquota", str(r.year), r.get_category_display(), f"{r.rate}%"])

    return {
        TAB_SUMMARY: summary_rows,
        TAB_EXPENSES: expense_rows,
        TAB_DEADLINES: deadline_rows,
        TAB_CONFIG: config_rows,
    }


def _header_style_request(sheet_id: int, row_index: int, col_count: int, bg: dict) -> dict:
    return {
        "repeatCell": {
            "range": {
                "sheetId": sheet_id,
                "startRowIndex": row_index,
                "endRowIndex": row_index + 1,
                "startColumnIndex": 0,
                "endColumnIndex": col_count,
            },
            "cell": {
                "userEnteredFormat": {
                    "backgroundColor": bg,
                    "textFormat": {"foregroundColor": _WHITE, "bold": True, "fontSize": 10},
                    "verticalAlignment": "MIDDLE",
                }
            },
            "fields": "userEnteredFormat(backgroundColor,textFormat,verticalAlignment)",
        }
    }


def _currency_format_request(
    sheet_id: int, start_row: int, end_row: int, start_col: int, end_col: int
) -> dict:
    return {
        "repeatCell": {
            "range": {
                "sheetId": sheet_id,
                "startRowIndex": start_row,
                "endRowIndex": end_row,
                "startColumnIndex": start_col,
                "endColumnIndex": end_col,
            },
            "cell": {
                "userEnteredFormat": {
                    "numberFormat": {"type": "CURRENCY", "pattern": "#,##0.00 €"},
                    "horizontalAlignment": "RIGHT",
                }
            },
            "fields": "userEnteredFormat(numberFormat,horizontalAlignment)",
        }
    }


def _build_formatting_requests(
    sheet_ids: dict[str, int], payload: dict[str, list[list[Any]]]
) -> list[dict]:
    requests: list[dict] = []
    tab_colors = {
        TAB_SUMMARY: _SLATE_BLUE,
        TAB_EXPENSES: _TERRACOTTA,
        TAB_DEADLINES: {"red": 0.72, "green": 0.55, "blue": 0.18},
        TAB_CONFIG: {"red": 0.38, "green": 0.38, "blue": 0.38},
    }

    for title, sid in sheet_ids.items():
        rows = payload[title]
        col_count = max((len(r) for r in rows), default=4)
        requests.append(
            {
                "updateSheetProperties": {
                    "properties": {
                        "sheetId": sid,
                        "tabColorStyle": {"rgbColor": tab_colors[title]},
                        "gridProperties": {"frozenRowCount": 1},
                    },
                    "fields": "tabColorStyle,gridProperties.frozenRowCount",
                }
            }
        )
        requests.append(
            {
                "autoResizeDimensions": {
                    "dimensions": {
                        "sheetId": sid,
                        "dimension": "COLUMNS",
                        "startIndex": 0,
                        "endIndex": col_count,
                    }
                }
            }
        )

    # Rich formatting on Riepilogo
    sum_id = sheet_ids[TAB_SUMMARY]
    sum_rows = payload[TAB_SUMMARY]
    supplier_start_row = 12
    supplier_end_row = supplier_start_row
    while supplier_end_row < len(sum_rows) and sum_rows[supplier_end_row][0] != "":
        supplier_end_row += 1

    requests.extend(
        [
            _header_style_request(sum_id, 0, 4, _SLATE_BLUE),
            _header_style_request(sum_id, 3, 4, _SLATE_BLUE),
            _header_style_request(sum_id, 11, 4, _TERRACOTTA),
            _currency_format_request(sum_id, 4, 10, 1, 2),
            _currency_format_request(sum_id, supplier_start_row, supplier_end_row, 1, 2),
            {
                "repeatCell": {
                    "range": {
                        "sheetId": sum_id,
                        "startRowIndex": supplier_start_row,
                        "endRowIndex": supplier_end_row,
                        "startColumnIndex": 2,
                        "endColumnIndex": 3,
                    },
                    "cell": {
                        "userEnteredFormat": {
                            "numberFormat": {"type": "PERCENT", "pattern": "0.0%"},
                            "horizontalAlignment": "RIGHT",
                        }
                    },
                    "fields": "userEnteredFormat(numberFormat,horizontalAlignment)",
                }
            },
            {
                "addChart": {
                    "chart": {
                        "spec": {
                            "title": "Divisione costi per fornitore",
                            "pieChart": {
                                "legendPosition": "RIGHT_LEGEND",
                                "domain": {
                                    "sourceRange": {
                                        "sources": [
                                            {
                                                "sheetId": sum_id,
                                                "startRowIndex": 11,
                                                "endRowIndex": supplier_end_row,
                                                "startColumnIndex": 0,
                                                "endColumnIndex": 1,
                                            }
                                        ]
                                    }
                                },
                                "series": {
                                    "sourceRange": {
                                        "sources": [
                                            {
                                                "sheetId": sum_id,
                                                "startRowIndex": 11,
                                                "endRowIndex": supplier_end_row,
                                                "startColumnIndex": 1,
                                                "endColumnIndex": 2,
                                            }
                                        ]
                                    }
                                },
                            },
                        },
                        "position": {
                            "overlayPosition": {
                                "anchorCell": {"sheetId": sum_id, "rowIndex": 0, "columnIndex": 5},
                                "widthPixels": 620,
                                "heightPixels": 380,
                            }
                        },
                    }
                }
            },
        ]
    )

    # Header + alternating colors + currency on Spese, Scadenze, Config
    for tab in [TAB_EXPENSES, TAB_DEADLINES, TAB_CONFIG]:
        sid = sheet_ids[tab]
        rows = payload[tab]
        cols = len(rows[0])
        requests.append(_header_style_request(sid, 0, cols, _SLATE_BLUE))
        if len(rows) > 1:
            for r_idx in range(1, len(rows)):
                bg = _STONE_LIGHT if r_idx % 2 == 1 else _WHITE
                requests.append(
                    {
                        "repeatCell": {
                            "range": {
                                "sheetId": sid,
                                "startRowIndex": r_idx,
                                "endRowIndex": r_idx + 1,
                                "startColumnIndex": 0,
                                "endColumnIndex": cols,
                            },
                            "cell": {
                                "userEnteredFormat": {
                                    "backgroundColor": bg,
                                    "textFormat": {"foregroundColor": _INK},
                                }
                            },
                            "fields": "userEnteredFormat(backgroundColor,textFormat)",
                        }
                    }
                )
    if len(payload[TAB_EXPENSES]) > 1:
        requests.append(
            _currency_format_request(sheet_ids[TAB_EXPENSES], 1, len(payload[TAB_EXPENSES]), 10, 11)
        )
    if len(payload[TAB_DEADLINES]) > 1:
        requests.append(
            _currency_format_request(sheet_ids[TAB_DEADLINES], 1, len(payload[TAB_DEADLINES]), 3, 4)
        )

    return requests


def _open_gspread_client(creds_path: str) -> Any:
    """Open gspread client using Service Account JSON or personal Google OAuth JSON."""
    raw = json.loads(settings.GOOGLE_CREDENTIALS_PATH.read_text(encoding="utf-8"))
    if "installed" in raw or "web" in raw:
        token_path = settings.GOOGLE_CREDENTIALS_PATH.parent / "google_authorized_user.json"
        return gspread.oauth(
            credentials_filename=creds_path,
            authorized_user_filename=str(token_path),
        )
    return gspread.service_account(filename=creds_path)


def sync_to_google_sheets(
    *,
    force: bool = False,
    client_factory: Callable[[str], Any] | None = None,
) -> tuple[bool, str]:
    """Push current Renovault data and architectural formatting to Google Sheets."""
    cfg = GoogleSyncSettings.get_solo()
    if not force and not cfg.auto_sync:
        return False, "Sincronizzazione automatica disattivata."

    sheet_id = extract_spreadsheet_id(cfg.spreadsheet_id)
    if not sheet_id:
        return False, "ID o URL del foglio Google non configurato."

    creds_path = settings.GOOGLE_CREDENTIALS_PATH
    if not creds_path.exists():
        return False, "File JSON del Service Account non caricato."

    with _sync_lock:
        try:
            factory = client_factory or _open_gspread_client
            gc = factory(str(creds_path))
            spreadsheet = gc.open_by_key(sheet_id)
            existing = {ws.title: ws for ws in spreadsheet.worksheets()}
            payload = build_sheets_payload()

            sheet_ids: dict[str, int] = {}
            for title in TAB_ORDER:
                ws = existing.get(title)
                if ws is None:
                    ws = spreadsheet.add_worksheet(title=title, rows=200, cols=12)
                ws.clear()
                ws.update(payload[title], range_name="A1", value_input_option="USER_ENTERED")
                sheet_ids[title] = ws.id

            # Remove default/obsolete worksheets if present
            for obsolete_name in ("Sheet1", "Foglio1", "📁 Documenti"):
                if obsolete_name in existing and obsolete_name not in sheet_ids:
                    spreadsheet.del_worksheet(existing[obsolete_name])

            spreadsheet.batch_update({"requests": _build_formatting_requests(sheet_ids, payload)})

            cfg.last_synced_at = timezone.now()
            cfg.last_status = "Sincronizzato con successo"
            cfg.pending_sync = False
            cfg.save(update_fields=["last_synced_at", "last_status", "pending_sync"])
            return True, cfg.last_status
        except Exception as exc:  # pragma: no cover - network/API error fallback
            cfg.last_status = f"Errore: {exc}"
            cfg.pending_sync = True
            cfg.save(update_fields=["last_status", "pending_sync"])
            return False, cfg.last_status


def _run_background_sync() -> None:  # pragma: no cover - background thread runner
    close_old_connections()
    try:
        sync_to_google_sheets(force=False)
    finally:
        close_old_connections()


def sync_if_enabled() -> None:
    """Trigger non-blocking/safe auto-sync if configured, persisting pending state."""
    cfg = GoogleSyncSettings.get_solo()
    if (
        cfg.auto_sync
        and extract_spreadsheet_id(cfg.spreadsheet_id)
        and settings.GOOGLE_CREDENTIALS_PATH.exists()
    ):
        cfg.pending_sync = True
        cfg.save(update_fields=["pending_sync"])
        if getattr(settings, "GOOGLE_SYNC_ASYNC", True):  # pragma: no cover - async thread
            transaction.on_commit(
                lambda: threading.Thread(target=_run_background_sync, daemon=True).start()
            )
        else:
            sync_to_google_sheets(force=False)


def flush_pending_sync(*, client_factory: Callable[[str], Any] | None = None) -> bool:
    """Sync pending local changes if auto_sync is configured and pending_sync is True."""
    cfg = GoogleSyncSettings.get_solo()
    if (
        not cfg.pending_sync
        or not cfg.auto_sync
        or not extract_spreadsheet_id(cfg.spreadsheet_id)
        or not settings.GOOGLE_CREDENTIALS_PATH.exists()
    ):
        return False
    ok, _ = sync_to_google_sheets(force=False, client_factory=client_factory)
    return ok


def _parse_sheet_date(raw: str) -> date | None:
    cleaned = str(raw).strip()
    if not cleaned:
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None


def _parse_sheet_decimal(raw: Any) -> Decimal | None:
    cleaned = str(raw).replace("€", "").replace(" ", "").strip()
    if not cleaned:
        return None
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def import_from_google_sheets(
    *,
    client_factory: Callable[[str], Any] | None = None,
) -> tuple[bool, str]:
    """Import configuration, expenses, and deadlines from Google Sheets into local SQLite."""
    cfg = GoogleSyncSettings.get_solo()
    sheet_id = extract_spreadsheet_id(cfg.spreadsheet_id)
    if not sheet_id:
        return False, "ID o URL del foglio Google non configurato."

    creds_path = settings.GOOGLE_CREDENTIALS_PATH
    if not creds_path.exists():
        return False, "File JSON credenziali Google non caricato."

    try:
        factory = client_factory or _open_gspread_client
        gc = factory(str(creds_path))
        spreadsheet = gc.open_by_key(sheet_id)
        worksheets = {ws.title: ws for ws in spreadsheet.worksheets()}

        counts = {"persone": 0, "conti": 0, "fornitori": 0, "spese": 0, "scadenze": 0}

        with transaction.atomic():
            if TAB_CONFIG in worksheets:
                for row in worksheets[TAB_CONFIG].get_all_values()[1:]:
                    if len(row) < 2 or not row[1].strip():
                        continue
                    section, name = row[0].strip(), row[1].strip()
                    d1 = row[2].strip() if len(row) > 2 else ""
                    d2 = row[3].strip() if len(row) > 3 else ""
                    if section == "Persona":
                        _, created = Person.objects.get_or_create(name=name)
                        counts["persone"] += int(created)
                    elif section == "Conto":
                        _, created = Account.objects.get_or_create(
                            name=name,
                            defaults={"iban": d1, "is_joint": d2 in {"Condiviso", "50/50"}},
                        )
                        counts["conti"] += int(created)
                    elif section == "Fornitore":
                        _, created = Supplier.objects.get_or_create(
                            name=name,
                            defaults={"vat_number": d1, "iban": d2},
                        )
                        counts["fornitori"] += int(created)
                    elif section == "Aliquota":
                        cat = (
                            Expense.Category.MOBILI
                            if "mobili" in d1.lower()
                            else Expense.Category.RISTRUTTURAZIONE
                        )
                        rate_val = _parse_sheet_decimal(d2.replace("%", ""))
                        if rate_val is not None:
                            DeductionRate.objects.update_or_create(
                                year=int(name),
                                category=cat,
                                defaults={"rate": rate_val},
                            )

            people_by_name = {p.name: p for p in Person.objects.all()}
            accounts_by_name = {a.name: a for a in Account.objects.all()}
            suppliers_by_name = {s.name: s for s in Supplier.objects.all()}

            if TAB_EXPENSES in worksheets:
                for row in worksheets[TAB_EXPENSES].get_all_values()[1:]:
                    if len(row) < 10 or not row[3].strip():
                        continue
                    inv_date = _parse_sheet_date(row[0]) or timezone.localdate()
                    inv_num = row[1].strip()
                    sup_name = row[2].strip()
                    title = row[3].strip()
                    cat = (
                        Expense.Category.MOBILI
                        if "mobili" in row[4].lower()
                        else Expense.Category.RISTRUTTURAZIONE
                    )
                    rate_val = _parse_sheet_decimal(row[5]) or Decimal("50.00")
                    pay_date = _parse_sheet_date(row[7])
                    payer_name = row[8].strip()
                    if len(row) >= 11:
                        deducted_name = row[9].strip()
                        amount = _parse_sheet_decimal(row[10])
                    else:
                        deducted_name = ""
                        amount = _parse_sheet_decimal(row[9])
                    if amount is None:
                        continue

                    supplier = suppliers_by_name.get(sup_name)
                    if sup_name and supplier is None:
                        supplier = Supplier.objects.create(name=sup_name)
                        suppliers_by_name[sup_name] = supplier

                    paid_by = people_by_name.get(payer_name)
                    deducted_by = people_by_name.get(deducted_name)
                    payment_account = accounts_by_name.get(payer_name)

                    _, created = Expense.objects.get_or_create(
                        title=title,
                        date=inv_date,
                        amount=amount,
                        invoice_number=inv_num,
                        defaults={
                            "supplier": supplier,
                            "category": cat,
                            "deduction_rate": rate_val,
                            "payment_date": pay_date,
                            "paid_by": paid_by,
                            "deducted_by": deducted_by,
                            "payment_account": payment_account,
                        },
                    )
                    counts["spese"] += int(created)

            if TAB_DEADLINES in worksheets:
                for row in worksheets[TAB_DEADLINES].get_all_values()[1:]:
                    if len(row) < 5 or not row[1].strip():
                        continue
                    due_date = _parse_sheet_date(row[0]) or timezone.localdate()
                    title = row[1].strip()
                    cat_raw = row[2].strip().lower()
                    cat = Deadline.Category.PAGAMENTO
                    if "pratica" in cat_raw:
                        cat = Deadline.Category.PRATICA
                    elif "lavori" in cat_raw:
                        cat = Deadline.Category.LAVORI
                    elif "altro" in cat_raw:
                        cat = Deadline.Category.ALTRO
                    amount = _parse_sheet_decimal(row[3])
                    is_completed = row[4].strip().lower() == "completata"
                    notes = row[5].strip() if len(row) > 5 else ""

                    _, created = Deadline.objects.get_or_create(
                        title=title,
                        due_date=due_date,
                        defaults={
                            "category": cat,
                            "amount": amount,
                            "is_completed": is_completed,
                            "notes": notes,
                        },
                    )
                    counts["scadenze"] += int(created)

        summary_msg = (
            f"Importato da Google Sheet: {counts['persone']} persone, "
            f"{counts['conti']} conti, {counts['fornitori']} fornitori, "
            f"{counts['spese']} spese, {counts['scadenze']} scadenze."
        )
        cfg.last_synced_at = timezone.now()
        cfg.last_status = summary_msg
        cfg.save(update_fields=["last_synced_at", "last_status"])
        return True, summary_msg
    except Exception as exc:  # pragma: no cover - network/API error fallback
        cfg.last_status = f"Errore importazione: {exc}"
        cfg.save(update_fields=["last_status"])
        return False, cfg.last_status
