from datetime import date
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from core.models import Account, DeductionRate, Expense, Person, ProjectSettings, Supplier
from core.services import (
    calculate_expenses_summary,
    get_deduction_rate,
    suggest_deduction_rate,
)


def test_suggest_deduction_rate_by_italian_law():
    # Ristrutturazione prima casa: 50% in 2025-2026, 36% from 2027
    assert suggest_deduction_rate(Expense.Category.RISTRUTTURAZIONE, date(2026, 6, 1)) == Decimal(
        "50.00"
    )
    assert suggest_deduction_rate(Expense.Category.RISTRUTTURAZIONE, date(2027, 1, 15)) == Decimal(
        "36.00"
    )
    # Bonus Mobili: 50% in 2026
    assert suggest_deduction_rate(Expense.Category.MOBILI, date(2026, 6, 1)) == Decimal("50.00")


@pytest.mark.django_db
def test_settings_page_account_and_supplier_crud(client):
    res_page = client.get(reverse("settings_page"))
    assert res_page.status_code == 200

    res_acc = client.post(
        reverse("account_create"),
        data={"name": "Conto Cointestato", "iban": "IT60X0542811101000000123456", "is_joint": "on"},
        HTTP_HX_REQUEST="true",
    )
    assert res_acc.status_code == 200
    acc = Account.objects.get(name="Conto Cointestato")
    assert acc.is_joint is True
    assert "Conto Cointestato" in str(acc)

    res_sup = client.post(
        reverse("supplier_create"),
        data={
            "name": "Edilizia Rossi Srl",
            "vat_number": "12345678901",
            "iban": "IT11A0306909606100000012345",
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_sup.status_code == 200
    sup = Supplier.objects.get(name="Edilizia Rossi Srl")
    assert sup.vat_number == "12345678901"
    assert "Edilizia Rossi Srl" in str(sup)
    sup_html = res_sup.content.decode()
    assert "50/50" not in sup_html
    assert "Conto condiviso" in sup_html
    assert "ph-users" in sup_html
    assert 'aria-label="Conto condiviso"' in sup_html
    assert "+ Aggiungi persona" in sup_html
    assert "+ Aggiungi conto" in sup_html
    assert 'id="person-create-modal"' in sup_html
    assert 'id="person-delete-modal"' in sup_html
    assert 'id="account-form-modal"' in sup_html
    assert 'id="person-create-indicator"' in sup_html
    assert 'id="person-delete-indicator"' in sup_html
    assert 'id="account-modal-indicator"' in sup_html
    assert "ph-pencil-simple" in sup_html
    assert "ph-trash" in sup_html
    assert "Gestisci / Rimuovi" not in sup_html

    # Update account
    res_acc_upd = client.post(
        reverse("account_update", args=[acc.pk]),
        data={"name": "Conto Sella", "iban": "IT00TEST", "is_joint": ""},
        HTTP_HX_REQUEST="true",
    )
    assert res_acc_upd.status_code == 200
    acc.refresh_from_db()
    assert acc.name == "Conto Sella"
    assert acc.iban == "IT00TEST"
    assert acc.is_joint is False

    res_acc_bad = client.post(
        reverse("account_update", args=[acc.pk]),
        data={"name": ""},
        HTTP_HX_REQUEST="true",
    )
    assert res_acc_bad.status_code == 200
    acc.refresh_from_db()
    assert acc.name == "Conto Sella"

    # Delete supplier with no expenses
    res_del_sup = client.post(
        reverse("supplier_delete", args=[sup.pk]),
        HTTP_HX_REQUEST="true",
    )
    assert res_del_sup.status_code == 200
    assert not Supplier.objects.filter(pk=sup.pk).exists()

    # Delete account with no expenses
    res_del_acc = client.post(
        reverse("account_delete", args=[acc.pk]),
        HTTP_HX_REQUEST="true",
    )
    assert res_del_acc.status_code == 200
    assert not Account.objects.filter(pk=acc.pk).exists()


@pytest.mark.django_db
def test_person_delete_with_transfer_or_cascade(client):
    marco = Person.objects.create(name="Marco")
    giulia = Person.objects.create(name="Giulia")
    luca = Person.objects.create(name="Luca")

    exp1 = Expense.objects.create(
        title="Cartongesso",
        amount=Decimal("800.00"),
        date=date(2026, 5, 1),
        payment_date=date(2026, 5, 2),
        paid_by=marco,
        deducted_by=marco,
    )
    exp2 = Expense.objects.create(
        title="Porte",
        amount=Decimal("1200.00"),
        date=date(2026, 5, 10),
        payment_date=date(2026, 5, 12),
        paid_by=luca,
    )
    exp3 = Expense.objects.create(
        title="Sanitari",
        amount=Decimal("600.00"),
        date=date(2026, 5, 11),
        payment_date=date(2026, 5, 12),
        paid_by=None,
        deducted_by=luca,
    )

    # Transfer Marco's expenses to Giulia, then delete Marco
    settings_html = client.get(reverse("settings_page")).content.decode()
    assert "1 spesa associata" in settings_html
    assert "0 spese associate" in settings_html

    res_transfer = client.post(
        reverse("person_delete", args=[marco.pk]),
        data={"action": "transfer", "target_person": str(giulia.pk)},
        HTTP_HX_REQUEST="true",
    )
    assert res_transfer.status_code == 200
    assert not Person.objects.filter(pk=marco.pk).exists()
    exp1.refresh_from_db()
    assert exp1.paid_by == giulia
    assert exp1.deducted_by == giulia

    # Delete Luca and cascade-delete his expenses
    res_cascade = client.post(
        reverse("person_delete", args=[luca.pk]),
        data={"action": "delete_expenses"},
        HTTP_HX_REQUEST="true",
    )
    assert res_cascade.status_code == 200
    assert not Person.objects.filter(pk=luca.pk).exists()
    assert not Expense.objects.filter(pk=exp2.pk).exists()
    exp3.refresh_from_db()
    assert exp3.deducted_by is None


@pytest.mark.django_db
def test_unpaid_invoice_then_mark_paid_later(client, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    marco = Person.objects.create(name="Marco")
    sup = Supplier.objects.create(name="Termoidraulica Bianchi")

    # 1. Record invoice without payment
    res_create = client.post(
        reverse("expense_create"),
        data={
            "title": "Caldaia a condensazione",
            "invoice_number": "FT-2026-042",
            "supplier": str(sup.pk),
            "amount": "3000.00",
            "date": "2026-09-10",
            "category": Expense.Category.RISTRUTTURAZIONE,
            "deduction_rate": "50.00",
            "invoice_file": SimpleUploadedFile(
                "ft42.pdf", b"%PDF-1.4", content_type="application/pdf"
            ),
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_create.status_code == 200
    exp = Expense.objects.get(invoice_number="FT-2026-042")
    assert exp.is_paid is False
    assert exp.payment_date is None

    # Unpaid invoice is counted in total_invoiced and total_unpaid, NOT in tax refund yet
    summary_unpaid = calculate_expenses_summary()
    assert summary_unpaid["total_invoiced"] == Decimal("3000.00")
    assert summary_unpaid["total_unpaid"] == Decimal("3000.00")
    assert summary_unpaid["total_gross"] == Decimal("0.00")
    assert summary_unpaid["total_refund"] == Decimal("0.00")

    # 2. Mark paid later
    res_pay = client.post(
        reverse("expense_mark_paid", args=[exp.pk]),
        data={
            "payment_date": "2026-10-05",
            "paid_by": str(marco.pk),
            "receipt_file": SimpleUploadedFile(
                "bon42.pdf", b"%PDF-1.4", content_type="application/pdf"
            ),
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_pay.status_code == 200
    exp.refresh_from_db()
    assert exp.is_paid is True
    assert exp.payment_date == date(2026, 10, 5)
    assert exp.paid_by == marco

    summary_paid = calculate_expenses_summary()
    assert summary_paid["total_unpaid"] == Decimal("0.00")
    assert summary_paid["total_gross"] == Decimal("3000.00")
    assert summary_paid["total_refund"] == Decimal("1500.00")


@pytest.mark.django_db
def test_protected_account_supplier_and_invalid_forms(client):
    acc = Account.objects.create(name="Conto Comune", is_joint=True)
    sup = Supplier.objects.create(name="Fornitore Alfa")

    unpaid = Expense.objects.create(
        title="Acconto infissi",
        amount=Decimal("1000.00"),
        date=date(2026, 8, 1),
        supplier=sup,
    )
    assert unpaid.payer_label == "Da pagare"

    paid_via_acc = Expense.objects.create(
        title="Saldo infissi",
        amount=Decimal("2000.00"),
        date=date(2026, 8, 1),
        payment_date=date(2026, 8, 5),
        payment_account=acc,
        supplier=sup,
    )
    assert paid_via_acc.payer_label == "Conto Comune"

    # Invalid account & supplier forms
    assert (
        client.post(
            reverse("account_create"), data={"name": ""}, HTTP_HX_REQUEST="true"
        ).status_code
        == 200
    )
    assert (
        client.post(
            reverse("supplier_create"), data={"name": ""}, HTTP_HX_REQUEST="true"
        ).status_code
        == 200
    )

    # ProtectedError when deleting account or supplier linked to expenses
    res_acc_err = client.post(reverse("account_delete", args=[acc.pk]), HTTP_HX_REQUEST="true")
    assert "Impossibile eliminare il conto" in res_acc_err.content.decode()

    res_sup_err = client.post(reverse("supplier_delete", args=[sup.pk]), HTTP_HX_REQUEST="true")
    assert "Impossibile eliminare il fornitore" in res_sup_err.content.decode()

    # Non-HTMX redirect on expense_create
    res_exp_redirect = client.post(
        reverse("expense_create"),
        data={
            "title": "Materiali",
            "amount": "150.00",
            "date": "2026-08-10",
            "category": Expense.Category.RISTRUTTURAZIONE,
        },
    )
    assert res_exp_redirect.status_code == 302
    assert res_exp_redirect["Location"] == reverse("expenses")


@pytest.mark.django_db
def test_deduction_rate_settings_crud_and_auto_lookup(client):
    # Configure custom 36% rate for Ristrutturazione 2026 (e.g. seconda casa)
    res_save = client.post(
        reverse("deduction_rate_save"),
        data={
            "year": "2026",
            "category": Expense.Category.RISTRUTTURAZIONE,
            "rate": "36.00",
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_save.status_code == 200
    rule = DeductionRate.objects.get(year=2026, category=Expense.Category.RISTRUTTURAZIONE)
    assert rule.rate == Decimal("36.00")
    assert "2026" in str(rule)

    # Auto lookup uses configured rate for 2026 Ristrutturazione, statutory 50% for Mobili
    assert get_deduction_rate(Expense.Category.RISTRUTTURAZIONE, date(2026, 6, 1)) == Decimal(
        "36.00"
    )
    assert get_deduction_rate(Expense.Category.MOBILI, date(2026, 6, 1)) == Decimal("50.00")

    # Creating an expense without deduction_rate field uses configured rate
    client.post(
        reverse("expense_create"),
        data={
            "title": "Tetto",
            "amount": "1000.00",
            "date": "2026-06-01",
            "is_paid": "on",
            "payment_date": "2026-06-05",
            "category": Expense.Category.RISTRUTTURAZIONE,
            "invoice_file": SimpleUploadedFile(
                "tetto.pdf", b"%PDF-1.4", content_type="application/pdf"
            ),
            "receipt_file": SimpleUploadedFile(
                "bon_tetto.pdf", b"%PDF-1.4", content_type="application/pdf"
            ),
        },
        HTTP_HX_REQUEST="true",
    )
    exp = Expense.objects.get(title="Tetto")
    assert exp.deduction_rate == Decimal("36.00")

    # Invalid rate form & delete rule
    res_bad = client.post(
        reverse("deduction_rate_save"),
        data={"year": "2026", "category": Expense.Category.MOBILI, "rate": "150"},
        HTTP_HX_REQUEST="true",
    )
    assert res_bad.status_code == 200

    res_del = client.post(
        reverse("deduction_rate_delete", args=[rule.pk]),
        HTTP_HX_REQUEST="true",
    )
    assert res_del.status_code == 200
    assert not DeductionRate.objects.filter(pk=rule.pk).exists()


@pytest.mark.django_db
def test_project_title_settings_and_dashboard(client):
    home_res = client.get(reverse("home"))
    assert home_res.status_code == 200
    assert "Progetto Ristrutturazione" in home_res.content.decode()

    cfg = ProjectSettings.get_solo()
    assert str(cfg) == "Progetto Ristrutturazione"

    save_res = client.post(
        reverse("project_settings_save"),
        data={"title": "Casa al Mare 2026"},
        HTTP_HX_REQUEST="true",
    )
    assert save_res.status_code == 200
    assert "Casa al Mare 2026" in save_res.content.decode()

    cfg.refresh_from_db()
    assert cfg.title == "Casa al Mare 2026"

    updated_home = client.get(reverse("home"))
    assert updated_home.status_code == 200
    assert "Casa al Mare 2026" in updated_home.content.decode()

    bad_res = client.post(
        reverse("project_settings_save"),
        data={"title": "   "},
        HTTP_HX_REQUEST="true",
    )
    assert bad_res.status_code == 200
    cfg.refresh_from_db()
    assert cfg.title == "Casa al Mare 2026"
