import json
from datetime import date
from decimal import Decimal

import gspread
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from core.models import (
    Account,
    Deadline,
    DeductionRate,
    Document,
    Expense,
    GoogleSyncSettings,
    Person,
    Supplier,
)
from core.sheets_sync import (
    TAB_CONFIG,
    TAB_DEADLINES,
    TAB_EXPENSES,
    TAB_SUMMARY,
    _open_gspread_client,
    _parse_sheet_date,
    _parse_sheet_decimal,
    build_sheets_payload,
    extract_spreadsheet_id,
    flush_pending_sync,
    import_from_google_sheets,
    sync_if_enabled,
    sync_to_google_sheets,
)


def test_extract_spreadsheet_id_from_url_or_raw():
    url = "https://docs.google.com/spreadsheets/d/1AbCDefGhIjkLMNopQRstUVwxyz123456/edit#gid=0"
    assert extract_spreadsheet_id(url) == "1AbCDefGhIjkLMNopQRstUVwxyz123456"
    assert extract_spreadsheet_id("1AbCDefGhIjkLMNopQRstUVwxyz123456") == (
        "1AbCDefGhIjkLMNopQRstUVwxyz123456"
    )
    assert extract_spreadsheet_id("  ") == ""


@pytest.mark.django_db
def test_build_sheets_payload_contains_all_tabs():
    marco = Person.objects.create(name="Marco")
    Person.objects.create(name="Giulia")
    acc = Account.objects.create(name="Conto Comune", is_joint=True)
    sup = Supplier.objects.create(name="Edilizia Rossi", vat_number="12345678901")
    Expense.objects.create(
        title="Demolizione",
        invoice_number="FT-1",
        supplier=sup,
        amount=Decimal("2000.00"),
        date=date(2026, 4, 1),
        payment_date=date(2026, 4, 5),
        paid_by=marco,
        payment_account=acc,
        category=Expense.Category.RISTRUTTURAZIONE,
    )
    Deadline.objects.create(
        title="Saldo lavori",
        due_date=date(2026, 12, 20),
        amount=Decimal("1000.00"),
    )
    Document.objects.create(
        title="CILA",
        category=Document.Category.PRATICA,
        document_date=date(2026, 3, 10),
        file="documents/2026/03/cila.pdf",
    )

    payload = build_sheets_payload()

    assert set(payload.keys()) == {
        TAB_SUMMARY,
        TAB_EXPENSES,
        TAB_DEADLINES,
        TAB_CONFIG,
    }
    assert "Detratta da" in payload[TAB_EXPENSES][0]
    assert any("Demolizione" in row for row in payload[TAB_EXPENSES])
    assert any("Saldo lavori" in row for row in payload[TAB_DEADLINES])
    assert any("Giulia" in row for row in payload[TAB_CONFIG])
    assert any("Condiviso" in row for row in payload[TAB_CONFIG])
    assert not any("50/50" in row for row in payload[TAB_CONFIG])
    assert any("COSTI PER FORNITORE" in str(row[0]) for row in payload[TAB_SUMMARY])
    assert any("Edilizia Rossi" in str(row[0]) for row in payload[TAB_SUMMARY])
    assert not any("PROIEZIONE RIMBORSI 10 ANNI" in str(row[0]) for row in payload[TAB_SUMMARY])


class FakeWorksheet:
    def __init__(self, title: str, sheet_id: int) -> None:
        self.title = title
        self.id = sheet_id
        self.cleared = False
        self.updated_values: list[list] = []

    def clear(self) -> None:
        self.cleared = True

    def update(self, values: list[list], range_name: str = "A1", **_kwargs) -> None:
        self.updated_values = values

    def get_all_values(self) -> list[list]:
        return self.updated_values


class FakeSpreadsheet:
    def __init__(self) -> None:
        self._sheets: dict[str, FakeWorksheet] = {
            "Sheet1": FakeWorksheet("Sheet1", 0),
        }
        self._next_id = 1
        self.batch_requests: list[dict] = []

    def worksheets(self) -> list[FakeWorksheet]:
        return list(self._sheets.values())

    def add_worksheet(self, title: str, rows: int = 100, cols: int = 20) -> FakeWorksheet:
        ws = FakeWorksheet(title, self._next_id)
        self._next_id += 1
        self._sheets[title] = ws
        return ws

    def del_worksheet(self, ws: FakeWorksheet) -> None:
        self._sheets.pop(ws.title, None)

    def batch_update(self, body: dict) -> None:
        self.batch_requests.extend(body.get("requests", []))


class FakeGspreadClient:
    def __init__(self, spreadsheet: FakeSpreadsheet) -> None:
        self.spreadsheet = spreadsheet
        self.opened_key = ""

    def open_by_key(self, key: str) -> FakeSpreadsheet:
        self.opened_key = key
        return self.spreadsheet


@pytest.mark.django_db
def test_sync_to_google_sheets_unconfigured_and_formatted_push(settings, tmp_path):
    settings.GOOGLE_CREDENTIALS_PATH = tmp_path / "google_service_account.json"

    # 1. Unconfigured returns False safely
    ok, msg = sync_to_google_sheets(force=True)
    assert ok is False
    assert "ID" in msg

    # 2. Missing credentials file
    cfg = GoogleSyncSettings.get_solo()
    cfg.spreadsheet_id = "https://docs.google.com/spreadsheets/d/SHEET123/edit"
    cfg.save()
    ok, msg = sync_to_google_sheets(force=True)
    assert ok is False
    assert "Service Account" in msg

    # 3. Valid credentials + fake client pushes all 5 tabs & formatting/chart
    settings.GOOGLE_CREDENTIALS_PATH.write_text(
        json.dumps({"client_email": "renovault@test.iam.gserviceaccount.com"}),
        encoding="utf-8",
    )
    fake_sheet = FakeSpreadsheet()
    fake_client = FakeGspreadClient(fake_sheet)

    ok, msg = sync_to_google_sheets(force=True, client_factory=lambda _path: fake_client)
    assert ok is True
    assert fake_client.opened_key == "SHEET123"
    assert TAB_SUMMARY in fake_sheet._sheets
    assert TAB_EXPENSES in fake_sheet._sheets
    chart_reqs = [req["addChart"] for req in fake_sheet.batch_requests if "addChart" in req]
    assert len(chart_reqs) == 1
    assert "pieChart" in chart_reqs[0]["chart"]["spec"]
    assert "basicChart" not in chart_reqs[0]["chart"]["spec"]

    cfg.refresh_from_db()
    assert cfg.last_synced_at is not None


@pytest.mark.django_db
def test_google_sync_settings_ui_save_and_manual_sync(client, settings, tmp_path):
    settings.GOOGLE_CREDENTIALS_PATH = tmp_path / "google_service_account.json"
    creds_payload = json.dumps({"client_email": "bot@renovault.iam.gserviceaccount.com"}).encode()
    creds_file = SimpleUploadedFile("sa.json", creds_payload, content_type="application/json")

    res_save = client.post(
        reverse("google_sync_save"),
        data={
            "spreadsheet_id": "https://docs.google.com/spreadsheets/d/ABC999/edit",
            "auto_sync": "on",
            "credentials_file": creds_file,
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_save.status_code == 200
    assert settings.GOOGLE_CREDENTIALS_PATH.exists()
    cfg = GoogleSyncSettings.get_solo()
    assert cfg.spreadsheet_id == "ABC999"
    assert "ABC999" in str(cfg)
    assert "bot@renovault.iam.gserviceaccount.com" in res_save.content.decode()

    # Manual sync button endpoint (triggers error cleanly if network/key invalid)
    res_now = client.post(reverse("google_sync_now"), HTTP_HX_REQUEST="true")
    assert res_now.status_code == 200


@pytest.mark.django_db
def test_google_sync_edge_cases(settings, tmp_path):
    creds_path = tmp_path / "bad.json"
    settings.GOOGLE_CREDENTIALS_PATH = creds_path
    creds_path.write_text("{not-json", encoding="utf-8")

    from core.sheets_sync import get_service_account_email, sync_if_enabled

    assert get_service_account_email() == ""

    cfg = GoogleSyncSettings.get_solo()
    cfg.spreadsheet_id = "SHEET123"
    cfg.auto_sync = False
    cfg.save()
    ok, _ = sync_to_google_sheets(force=False)
    assert ok is False

    # Re-enable auto_sync with valid JSON & test sync_if_enabled (safe fallback on bad creds)
    creds_path.write_text(json.dumps({"client_email": "x@y.iam.gserviceaccount.com"}))
    cfg.auto_sync = True
    cfg.save()
    sync_if_enabled()

    # Also test payload with settlements & completed/overdue deadlines
    marco = Person.objects.create(name="Marco")
    Person.objects.create(name="Giulia")
    Expense.objects.create(
        title="Spesa",
        amount=Decimal("200.00"),
        date=date(2026, 5, 1),
        payment_date=date(2026, 5, 2),
        paid_by=marco,
    )
    Deadline.objects.create(title="Fatta", due_date=date(2026, 1, 1), is_completed=True)

    fake_sheet = FakeSpreadsheet()
    fake_client = FakeGspreadClient(fake_sheet)
    ok, _ = sync_to_google_sheets(force=True, client_factory=lambda _p: fake_client)
    assert ok is True


@pytest.mark.django_db
def test_import_from_google_sheets_populates_empty_database(client, settings, tmp_path):
    creds_path = tmp_path / "google_service_account.json"
    settings.GOOGLE_CREDENTIALS_PATH = creds_path
    creds_path.write_text(json.dumps({"type": "service_account", "client_email": "a@b.com"}))

    cfg = GoogleSyncSettings.get_solo()
    cfg.spreadsheet_id = "SHEET_IMPORT"
    cfg.save()

    # Build a populated FakeSpreadsheet, then wipe local DB to simulate a fresh install
    marco = Person.objects.create(name="Marco")
    Person.objects.create(name="Giulia")
    Account.objects.create(name="Conto Comune", is_joint=True)
    sup = Supplier.objects.create(name="Edilizia Rossi", vat_number="12345678901", iban="IT001")
    Expense.objects.create(
        title="Rifacimento bagno",
        invoice_number="FT-99",
        supplier=sup,
        amount=Decimal("4500.00"),
        date=date(2026, 5, 10),
        payment_date=date(2026, 5, 15),
        deducted_by=marco,
        category=Expense.Category.RISTRUTTURAZIONE,
    )
    Deadline.objects.create(
        title="Saldo bagno",
        due_date=date(2026, 12, 22),
        amount=Decimal("1500.00"),
    )

    fake_sheet = FakeSpreadsheet()
    fake_client = FakeGspreadClient(fake_sheet)
    ok, _ = sync_to_google_sheets(force=True, client_factory=lambda _p: fake_client)
    assert ok is True

    res_settings = client.get(reverse("settings_page"))
    settings_html = res_settings.content.decode()
    assert "ph-check-circle" in settings_html
    assert 'title="Sincronizzato con successo"' in settings_html
    assert ">Sincronizzato con successo<" not in settings_html

    # Wipe local data (simulating a brand-new Mac install)
    Expense.objects.all().delete()
    Deadline.objects.all().delete()
    Supplier.objects.all().delete()
    Account.objects.all().delete()
    Person.objects.all().delete()

    ok_imp, msg_imp = import_from_google_sheets(client_factory=lambda _p: fake_client)
    assert ok_imp is True
    assert "Importato" in msg_imp
    assert Person.objects.filter(name="Marco").exists()
    assert Person.objects.filter(name="Giulia").exists()
    assert Account.objects.filter(name="Conto Comune", is_joint=True).exists()
    assert Supplier.objects.filter(name="Edilizia Rossi", vat_number="12345678901").exists()
    exp = Expense.objects.get(title="Rifacimento bagno")
    assert exp.amount == Decimal("4500.00")
    assert exp.payment_date == date(2026, 5, 15)
    assert exp.deducted_by.name == "Marco"
    assert Deadline.objects.filter(title="Saldo bagno").exists()

    # Legacy 10-column expense row import fallback
    fake_sheet._sheets[TAB_EXPENSES].updated_values.append(
        [
            "20/05/2026",
            "FT-OLD",
            "Edilizia Rossi",
            "Spesa legacy",
            "Ristrutturazione",
            "50",
            "Pagata",
            "20/05/2026",
            "Condivisa",
            "300.00",
        ]
    )
    ok_legacy, _ = import_from_google_sheets(client_factory=lambda _p: fake_client)
    assert ok_legacy is True
    assert Expense.objects.get(title="Spesa legacy").deducted_by is None

    # Endpoint test
    res_btn = client.post(reverse("google_import_now"), HTTP_HX_REQUEST="true")
    assert res_btn.status_code == 200


@pytest.mark.django_db
def test_offline_pending_sync_status_and_flush_endpoints(client, settings, tmp_path):
    creds_path = tmp_path / "creds.json"
    creds_path.write_text(json.dumps({"type": "service_account", "client_email": "a@b.com"}))
    settings.GOOGLE_CREDENTIALS_PATH = creds_path
    settings.GOOGLE_SYNC_ASYNC = False

    cfg = GoogleSyncSettings.get_solo()
    cfg.spreadsheet_id = "SHEET_OFFLINE"
    cfg.auto_sync = True
    cfg.save()
    assert cfg.pending_sync is False

    # Failed sync (offline) keeps pending_sync=True
    def failing_client(_path):
        raise OSError("Network unreachable")

    ok_fail, msg_fail = sync_to_google_sheets(force=True, client_factory=failing_client)
    assert ok_fail is False
    assert "Errore:" in msg_fail
    cfg.refresh_from_db()
    assert cfg.pending_sync is True

    # Banner & status endpoint reflect pending_sync=True
    home_html = client.get(reverse("home")).content.decode()
    assert 'id="sync-status-banner"' in home_html
    assert "syncStatusBanner" in home_html

    res_status = client.get(reverse("google_sync_status"))
    assert res_status.status_code == 200
    status_data = res_status.json()
    assert status_data["sync_configured"] is True
    assert status_data["pending_sync"] is True

    # flush_pending_sync clears pending_sync on success
    fake_sheet = FakeSpreadsheet()
    fake_client = FakeGspreadClient(fake_sheet)
    flushed = flush_pending_sync(client_factory=lambda _p: fake_client)
    assert flushed is True
    cfg.refresh_from_db()
    assert cfg.pending_sync is False

    # When not pending, flush_pending_sync is a no-op
    assert flush_pending_sync(client_factory=lambda _p: fake_client) is False

    # Manual flush endpoint
    cfg.pending_sync = True
    cfg.save(update_fields=["pending_sync"])
    res_flush = client.post(reverse("google_sync_flush"))
    assert res_flush.status_code == 200
    flush_data = res_flush.json()
    assert flush_data["pending_sync"] is True or flush_data["ok"] is False

    # sync_if_enabled marks pending_sync=True
    cfg.pending_sync = False
    cfg.save(update_fields=["pending_sync"])
    sync_if_enabled()
    cfg.refresh_from_db()
    assert cfg.pending_sync is True


@pytest.mark.django_db
def test_sheets_sync_parsing_oauth_and_import_edge_cases(settings, tmp_path, monkeypatch):
    # Parsers
    assert _parse_sheet_date("") is None
    assert _parse_sheet_date("invalid-date") is None
    assert _parse_sheet_decimal("") is None
    assert _parse_sheet_decimal("1.234,56 €") == Decimal("1234.56")
    assert _parse_sheet_decimal("12,50") == Decimal("12.50")
    assert _parse_sheet_decimal("not-a-number") is None

    # import_from_google_sheets missing config / creds
    cfg = GoogleSyncSettings.get_solo()
    cfg.spreadsheet_id = ""
    cfg.save()
    ok_no_id, _ = import_from_google_sheets()
    assert ok_no_id is False

    cfg.spreadsheet_id = "SHEET_EDGES"
    cfg.save()
    missing_creds = tmp_path / "missing.json"
    settings.GOOGLE_CREDENTIALS_PATH = missing_creds
    ok_no_creds, _ = import_from_google_sheets()
    assert ok_no_creds is False

    # OAuth credentials branch in _open_gspread_client
    oauth_creds = tmp_path / "oauth.json"
    oauth_creds.write_text(json.dumps({"installed": {"client_id": "123"}}))
    settings.GOOGLE_CREDENTIALS_PATH = oauth_creds
    called_with: dict = {}
    monkeypatch.setattr(
        gspread,
        "oauth",
        lambda **kwargs: called_with.update(kwargs) or "oauth-client",
    )
    assert _open_gspread_client(str(oauth_creds)) == "oauth-client"
    assert called_with["credentials_filename"] == str(oauth_creds)

    # DeductionRate in build_sheets_payload & import edge cases (blank/short rows, categories)
    DeductionRate.objects.create(
        year=2026,
        category=Expense.Category.RISTRUTTURAZIONE,
        rate=Decimal("50.00"),
    )
    payload = build_sheets_payload()
    assert any(row[0] == "Aliquota" and row[1] == "2026" for row in payload[TAB_CONFIG])

    fake_sheet = FakeSpreadsheet()
    fake_client = FakeGspreadClient(fake_sheet)
    sync_to_google_sheets(force=True, client_factory=lambda _p: fake_client)

    fake_sheet._sheets[TAB_CONFIG].updated_values.extend(
        [
            [""],
            ["Aliquota", "2027", "Mobili", "50%"],
        ]
    )
    fake_sheet._sheets[TAB_EXPENSES].updated_values.extend(
        [
            ["short"],
            [
                "20/05/2026",
                "FT-BAD",
                "",
                "Bad Amount",
                "Ristrutturazione",
                "50",
                "Pagata",
                "",
                "",
                "abc",
            ],
            [
                "20/05/2026",
                "FT-NEW",
                "Nuovo Fornitore",
                "Nuova Spesa",
                "Ristrutturazione",
                "50",
                "Pagata",
                "20/05/2026",
                "Condivisa",
                "Condivisa",
                "450.00",
            ],
        ]
    )
    fake_sheet._sheets[TAB_DEADLINES].updated_values.extend(
        [
            ["short"],
            ["01/07/2026", "Pratica Edilizia", "Pratica / Permesso", "", "Aperta", ""],
            ["02/07/2026", "Inizio Lavori", "Lavori / Consegna", "", "Aperta", ""],
            ["03/07/2026", "Varie", "Altro", "", "Aperta", ""],
        ]
    )

    ok_imp, _ = import_from_google_sheets(client_factory=lambda _p: fake_client)
    assert ok_imp is True
    assert DeductionRate.objects.filter(year=2027, category=Expense.Category.MOBILI).exists()
    assert Supplier.objects.filter(name="Nuovo Fornitore").exists()
    assert not Expense.objects.filter(title="Bad Amount").exists()
    assert Deadline.objects.get(title="Pratica Edilizia").category == Deadline.Category.PRATICA
    assert Deadline.objects.get(title="Inizio Lavori").category == Deadline.Category.LAVORI
    assert Deadline.objects.get(title="Varie").category == Deadline.Category.ALTRO
