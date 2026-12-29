from datetime import date
from decimal import Decimal

import pytest

from core.models import Account, Deadline, Expense, Person, Supplier

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]


def _attach_error_listeners(page):
    console_errors = []
    page_errors = []

    def on_console(msg):
        if msg.type == "error":
            console_errors.append(msg.text)

    def on_pageerror(err):
        page_errors.append(str(err))

    page.on("console", on_console)
    page.on("pageerror", on_pageerror)
    return console_errors, page_errors


def test_all_pages_render_without_console_or_page_errors(live_server, page, settings):
    settings.GOOGLE_SYNC_ASYNC = False

    enrico = Person.objects.create(name="Enrico")
    Account.objects.create(name="Conto Comune", iban="IT60X0542811101000000123456", is_joint=True)
    supplier = Supplier.objects.create(name="Edilcolor SRL")
    Expense.objects.create(
        title="Acconto lavori",
        supplier=supplier,
        category=Expense.Category.RISTRUTTURAZIONE,
        amount=Decimal("1000.00"),
        date=date(2026, 11, 1),
        payment_date=date(2026, 11, 2),
        paid_by=enrico,
        deducted_by=enrico,
    )
    Deadline.objects.create(title="CILA", due_date=date(2026, 12, 20))

    console_errors, page_errors = _attach_error_listeners(page)

    for path in ["/", "/scadenze/", "/documenti/", "/spese/", "/impostazioni/"]:
        response = page.goto(f"{live_server.url}{path}", wait_until="networkidle")
        assert response is not None
        assert response.status == 200
        assert page.evaluate("() => typeof window.Alpine !== 'undefined'")

    assert console_errors == [], f"Console errors detected: {console_errors}"
    assert page_errors == [], f"Page errors detected: {page_errors}"


def test_expenses_chartjs_and_alpine_filter(live_server, page, settings):
    settings.GOOGLE_SYNC_ASYNC = False

    enrico = Person.objects.create(name="Enrico")
    edil = Supplier.objects.create(name="Edilcolor SRL")
    mobili = Supplier.objects.create(name="Arredo Casa")
    Expense.objects.create(
        title="Acconto muratura",
        supplier=edil,
        category=Expense.Category.RISTRUTTURAZIONE,
        amount=Decimal("2500.00"),
        date=date(2026, 11, 1),
        payment_date=date(2026, 11, 2),
        paid_by=enrico,
    )
    Expense.objects.create(
        title="Divano soggiorno",
        supplier=mobili,
        category=Expense.Category.MOBILI,
        amount=Decimal("1200.00"),
        date=date(2026, 11, 5),
    )

    console_errors, page_errors = _attach_error_listeners(page)

    page.goto(f"{live_server.url}/spese/", wait_until="networkidle")

    # Verify Chart.js loaded and rendered a non-zero canvas with an active Chart instance
    assert page.evaluate("() => typeof window.Chart !== 'undefined'")
    canvas = page.locator("#expenses-workspace canvas").first
    canvas.wait_for(state="visible")
    box = canvas.bounding_box()
    assert box is not None
    assert box["width"] > 0 and box["height"] > 0
    has_chart_instance = page.evaluate(
        "() => Boolean(window.Chart.getChart(document.querySelector('#expenses-workspace canvas')))"
    )
    assert has_chart_instance is True

    # Toggle pie chart mode via Alpine
    page.get_by_role("button", name="Per chi ha pagato").click()
    assert page.get_by_role("heading", name="Costi per chi ha pagato").is_visible()

    # Filter expense table via Alpine x-show
    page.get_by_role("button", name="Bonus Mobili").click()
    page.get_by_text("Acconto muratura").wait_for(state="hidden")
    assert page.get_by_text("Divano soggiorno").is_visible()
    assert not page.get_by_text("Acconto muratura").is_visible()

    assert console_errors == [], f"Console errors detected: {console_errors}"
    assert page_errors == [], f"Page errors detected: {page_errors}"


def test_settings_alpine_and_htmx_modals(live_server, page, settings):
    settings.GOOGLE_SYNC_ASYNC = False

    console_errors, page_errors = _attach_error_listeners(page)

    page.goto(f"{live_server.url}/impostazioni/", wait_until="networkidle")

    # 1. Create person via Alpine modal + HTMX swap
    page.get_by_role("button", name="+ Aggiungi persona").click()
    person_modal = page.locator("#person-create-modal")
    assert person_modal.get_attribute("open") is not None
    person_modal.locator('input[name="name"]').fill("Marco")
    person_modal.get_by_role("button", name="Aggiungi persona").click()

    page.locator("#settings-workspace .font-medium", has_text="Marco").wait_for(state="visible")

    # 2. Create account via Alpine modal + HTMX swap
    page.get_by_role("button", name="+ Aggiungi conto").click()
    account_modal = page.locator("#account-form-modal")
    assert account_modal.get_attribute("open") is not None
    account_modal.locator('input[name="name"]').fill("Conto Test")
    account_modal.locator('input[name="iban"]').fill("IT60X0542811101000000123456")
    account_modal.locator('input[name="is_joint"]').check()
    account_modal.get_by_role("button", name="Aggiungi conto").click()

    page.locator("#settings-workspace").get_by_text("Conto Test").wait_for(state="visible")

    # 3. Edit account via Alpine modal + HTMX swap (regression test for openAccountEditModal)
    page.get_by_role("button", name="Modifica conto").first.click()
    account_modal = page.locator("#account-form-modal")
    assert account_modal.get_attribute("open") is not None
    assert account_modal.locator('input[name="name"]').input_value() == "Conto Test"
    account_modal.locator('input[name="name"]').fill("Conto Aggiornato")
    account_modal.get_by_role("button", name="Salva modifiche").click()

    page.locator("#settings-workspace").get_by_text("Conto Aggiornato").wait_for(state="visible")

    assert console_errors == [], f"Console errors detected: {console_errors}"
    assert page_errors == [], f"Page errors detected: {page_errors}"


def test_expense_edit_modal_roundtrip(live_server, page, settings, tmp_path):
    settings.GOOGLE_SYNC_ASYNC = False
    settings.MEDIA_ROOT = tmp_path

    enrico = Person.objects.create(name="Enrico")
    supplier = Supplier.objects.create(name="Edilcolor SRL")
    expense = Expense.objects.create(
        title="Acconto muratura",
        invoice_number="FT-100",
        supplier=supplier,
        category=Expense.Category.RISTRUTTURAZIONE,
        amount=Decimal("2500.00"),
        date=date(2026, 11, 1),
        payment_date=date(2026, 11, 2),
        paid_by=enrico,
        deducted_by=enrico,
        notes="Nota iniziale",
    )

    console_errors, page_errors = _attach_error_listeners(page)

    page.goto(f"{live_server.url}/spese/", wait_until="networkidle")

    page.get_by_role("button", name="Modifica spesa").first.click()
    edit_modal = page.locator("#edit-expense-modal")
    assert edit_modal.get_attribute("open") is not None
    assert edit_modal.locator('input[name="title"]').input_value() == "Acconto muratura"
    assert edit_modal.locator('input[name="date"]').input_value() == "2026-11-01"
    assert edit_modal.locator('input[name="payment_date"]').input_value() == "2026-11-02"
    assert edit_modal.locator('input[name="is_paid"]').is_checked()

    # Edit title and amount while keeping existing date and payment_date intact
    edit_modal.locator('input[name="title"]').fill("Saldo muratura")
    edit_modal.locator('input[name="amount"]').fill("3000.00")
    # Upload a receipt so paid validation passes when no receipt doc existed yet
    receipt_file = tmp_path / "bonifico.pdf"
    receipt_file.write_bytes(b"%PDF-1.4 receipt")
    edit_modal.locator('input[name="receipt_file"]').set_input_files(str(receipt_file))
    edit_modal.get_by_role("button", name="Salva modifiche").click()

    page.locator("#expenses-workspace").get_by_text("Saldo muratura").wait_for(state="visible")
    expense.refresh_from_db()
    assert expense.title == "Saldo muratura"
    assert expense.amount == Decimal("3000.00")
    assert expense.date == date(2026, 11, 1)
    assert expense.payment_date == date(2026, 11, 2)

    # Reopen modal to verify round-trip values and existing receipt label
    page.get_by_role("button", name="Modifica spesa").first.click()
    edit_modal = page.locator("#edit-expense-modal")
    assert edit_modal.locator('input[name="title"]').input_value() == "Saldo muratura"
    assert edit_modal.locator('input[name="date"]').input_value() == "2026-11-01"
    edit_modal.get_by_text("bonifico.pdf").wait_for(state="visible")

    assert console_errors == [], f"Console errors detected: {console_errors}"
    assert page_errors == [], f"Page errors detected: {page_errors}"
