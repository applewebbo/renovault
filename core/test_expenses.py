from datetime import date
from decimal import Decimal
from io import StringIO
from pathlib import Path

import pytest
import time_machine
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.urls import reverse

from core.models import Account, Document, Expense, Person, Supplier
from core.services import calculate_expenses_summary


@pytest.mark.django_db
def test_person_creation_via_htmx(client):
    response = client.post(
        reverse("person_create"),
        data={"name": "Marco"},
        HTTP_HX_REQUEST="true",
    )

    assert response.status_code == 200
    assert Person.objects.filter(name="Marco").exists()
    assert "Marco" in response.content.decode()


@pytest.mark.django_db
def test_expense_creation_individual_and_joint_account(client, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    marco = Person.objects.create(name="Marco")

    res_direct = client.post(
        reverse("expense_create"),
        data={
            "title": "Demolizione tramezzi",
            "amount": "2000.00",
            "date": "2026-05-10",
            "is_paid": "on",
            "payment_date": "2026-05-12",
            "category": Expense.Category.RISTRUTTURAZIONE,
            "paid_by": str(marco.pk),
            "deduction_rate": "50.00",
            "invoice_file": SimpleUploadedFile(
                "ft1.pdf", b"%PDF-1.4", content_type="application/pdf"
            ),
            "receipt_file": SimpleUploadedFile(
                "bon1.pdf", b"%PDF-1.4", content_type="application/pdf"
            ),
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_direct.status_code == 200

    res_joint = client.post(
        reverse("expense_create"),
        data={
            "title": "Divano soggiorno",
            "amount": "1000.00",
            "date": "2026-06-15",
            "is_paid": "on",
            "payment_date": "2026-06-16",
            "category": Expense.Category.MOBILI,
            "paid_by": "",
            "deduction_rate": "50.00",
            "invoice_file": SimpleUploadedFile(
                "ft2.pdf", b"%PDF-1.4", content_type="application/pdf"
            ),
            "receipt_file": SimpleUploadedFile(
                "bon2.pdf", b"%PDF-1.4", content_type="application/pdf"
            ),
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_joint.status_code == 200

    assert Expense.objects.count() == 2
    direct = Expense.objects.get(title="Demolizione tramezzi")
    joint = Expense.objects.get(title="Divano soggiorno")
    assert direct.paid_by == marco
    assert joint.paid_by is None
    assert direct.documents.count() == 2
    assert joint.documents.count() == 2


@pytest.mark.django_db
def test_summary_splits_joint_and_individual_and_calculates_10_year_refunds():
    marco = Person.objects.create(name="Marco")
    giulia = Person.objects.create(name="Giulia")

    # Marco pays 2000 for Ristrutturazione (50% -> 1000 refund over 10y = 100/y)
    Expense.objects.create(
        title="Impianto elettrico",
        amount=Decimal("2000.00"),
        date=date(2026, 3, 1),
        payment_date=date(2026, 3, 2),
        category=Expense.Category.RISTRUTTURAZIONE,
        paid_by=marco,
        deduction_rate=Decimal("50.00"),
    )
    # Giulia pays 400 for Mobili (50% -> 200 refund over 10y = 20/y)
    Expense.objects.create(
        title="Lampade",
        amount=Decimal("400.00"),
        date=date(2026, 4, 1),
        payment_date=date(2026, 4, 2),
        category=Expense.Category.MOBILI,
        paid_by=giulia,
        deduction_rate=Decimal("50.00"),
    )
    # Conto comune pays 600 for Mobili (50% -> 300 refund over 10y = 30/y)
    Expense.objects.create(
        title="Tavolo",
        amount=Decimal("600.00"),
        date=date(2026, 5, 1),
        payment_date=date(2026, 5, 2),
        category=Expense.Category.MOBILI,
        paid_by=None,
        deduction_rate=Decimal("50.00"),
    )

    summary = calculate_expenses_summary()

    assert summary["total_gross"] == Decimal("3000.00")
    assert summary["ristrutturazione_gross"] == Decimal("2000.00")
    assert summary["mobili_gross"] == Decimal("1000.00")
    assert summary["joint_total"] == Decimal("600.00")

    # Refunds: 1000 (ristrutturazione) + 500 (mobili) = 1500
    assert summary["ristrutturazione_refund"] == Decimal("1000.00")
    assert summary["mobili_refund"] == Decimal("500.00")
    assert summary["total_refund"] == Decimal("1500.00")
    assert summary["total_net"] == Decimal("1500.00")

    # Settlement: Marco paid 2000, Giulia paid 400 -> direct total 2400 -> 1200 each -> Giulia owes Marco 800
    assert len(summary["settlements"]) == 1
    assert summary["settlements"][0]["from_person"] == "Giulia"
    assert summary["settlements"][0]["to_person"] == "Marco"
    assert summary["settlements"][0]["amount"] == Decimal("800.00")

    # 10-year schedule: 2027..2036, each year 100 (ristrutturazione) + 50 (mobili) = 150
    schedule = summary["yearly_schedule"]
    assert len(schedule) == 10
    assert schedule[0]["year"] == 2027
    assert schedule[-1]["year"] == 2036
    assert schedule[0]["ristrutturazione_refund"] == Decimal("100.00")
    assert schedule[0]["mobili_refund"] == Decimal("50.00")
    assert schedule[0]["total_refund"] == Decimal("150.00")


@pytest.mark.django_db
def test_deduction_respects_bonus_mobili_cap():
    Person.objects.create(name="Marco")
    Expense.objects.create(
        title="Cucina completa",
        amount=Decimal("8000.00"),
        date=date(2026, 5, 1),
        payment_date=date(2026, 5, 2),
        category=Expense.Category.MOBILI,
        paid_by=None,
        deduction_rate=Decimal("50.00"),
    )

    summary = calculate_expenses_summary()

    # Cap is 5000.00 -> 50% of 5000 = 2500.00 refund over 10 years
    assert summary["mobili_gross"] == Decimal("8000.00")
    assert summary["mobili_eligible"] == Decimal("5000.00")
    assert summary["mobili_refund"] == Decimal("2500.00")
    assert summary["total_net"] == Decimal("5500.00")


@pytest.mark.django_db
def test_expense_list_and_delete(client):
    expense = Expense.objects.create(
        title="Vernice",
        amount=Decimal("120.00"),
        date=date(2026, 7, 1),
        category=Expense.Category.RISTRUTTURAZIONE,
    )

    page_res = client.get(reverse("expenses"))
    assert page_res.status_code == 200
    assert "Vernice" in page_res.content.decode()

    del_res = client.post(
        reverse("expense_delete", args=[expense.pk]),
        HTTP_HX_REQUEST="true",
    )
    assert del_res.status_code == 200
    assert not Expense.objects.filter(pk=expense.pk).exists()


@pytest.mark.django_db
def test_person_delete_protected_and_success(client):
    marco = Person.objects.create(name="Marco")
    giulia = Person.objects.create(name="Giulia")
    exp = Expense.objects.create(
        title="Piastrelle",
        amount=Decimal("500.00"),
        date=date(2026, 6, 1),
        payment_date=date(2026, 6, 2),
        paid_by=marco,
    )
    assert str(marco) == "Marco"
    assert "Piastrelle" in str(exp)
    assert exp.payer_label == "Marco"

    # Transfer with invalid target shows error message
    res_bad_transfer = client.post(
        reverse("person_delete", args=[marco.pk]),
        data={"action": "transfer", "target_person": str(marco.pk)},
        HTTP_HX_REQUEST="true",
    )
    assert res_bad_transfer.status_code == 200
    assert Person.objects.filter(pk=marco.pk).exists()
    assert "Seleziona" in res_bad_transfer.content.decode()

    # Giulia has no expenses, so she can be deleted
    res_ok = client.post(
        reverse("person_delete", args=[giulia.pk]),
        data={"action": "delete_expenses"},
        HTTP_HX_REQUEST="true",
    )
    assert res_ok.status_code == 200
    assert not Person.objects.filter(pk=giulia.pk).exists()


@pytest.mark.django_db
def test_invalid_forms_and_non_htmx_redirect(client):
    # Invalid person form (empty name)
    res_bad_person = client.post(
        reverse("person_create"),
        data={"name": ""},
        HTTP_HX_REQUEST="true",
    )
    assert res_bad_person.status_code == 200

    # Invalid expense form (negative amount)
    res_bad_expense = client.post(
        reverse("expense_create"),
        data={"title": "Test", "amount": "-10"},
        HTTP_HX_REQUEST="true",
    )
    assert res_bad_expense.status_code == 200

    # Non-HTMX POST redirects to settings page
    res_redirect = client.post(reverse("person_create"), data={"name": "Luca"})
    assert res_redirect.status_code == 302
    assert res_redirect["Location"] == reverse("settings_page")


@pytest.mark.django_db
def test_supplier_breakdown_and_expenses_pie_chart(client):
    assert calculate_expenses_summary()["supplier_breakdown"] == []

    sup_a = Supplier.objects.create(name="Edilizia Rossi")
    sup_b = Supplier.objects.create(name="Arredo Casa")

    Expense.objects.create(
        title="Opere murarie",
        supplier=sup_a,
        amount=Decimal("3000.00"),
        date=date(2026, 4, 1),
        payment_date=date(2026, 4, 2),
    )
    Expense.objects.create(
        title="Cartongesso",
        supplier=sup_a,
        amount=Decimal("1000.00"),
        date=date(2026, 4, 10),
    )
    Expense.objects.create(
        title="Tavolo",
        supplier=sup_b,
        amount=Decimal("1000.00"),
        date=date(2026, 5, 1),
        category=Expense.Category.MOBILI,
    )
    Expense.objects.create(
        title="Materiale vario",
        supplier=None,
        amount=Decimal("500.00"),
        date=date(2026, 5, 5),
    )

    summary = calculate_expenses_summary()
    breakdown = summary["supplier_breakdown"]
    assert len(breakdown) == 3
    assert breakdown[0]["name"] == "Edilizia Rossi"
    assert breakdown[0]["amount"] == Decimal("4000.00")
    assert breakdown[0]["count"] == 2
    assert breakdown[1]["name"] == "Arredo Casa"
    assert breakdown[1]["amount"] == Decimal("1000.00")
    assert breakdown[2]["name"] == "Senza fornitore"
    assert breakdown[2]["amount"] == Decimal("500.00")
    assert round(sum(item["percentage"] for item in breakdown), 2) == 100.0

    response = client.get(reverse("expenses"))
    assert response.status_code == 200
    content = response.content.decode()
    assert "Costi per fornitore" in content
    assert "Per fornitore" in content
    assert "Per chi ha pagato" in content
    assert "Edilizia Rossi" in content
    assert "Senza fornitore" in content
    assert "Rimborsi fiscali nei prossimi 10 anni" not in content

    # Payer breakdown includes paid person, Condivisa, and Da pagare
    marco = Person.objects.create(name="Marco")
    giulia = Person.objects.create(name="Giulia")
    Expense.objects.create(
        title="Idraulico",
        supplier=sup_a,
        amount=Decimal("2000.00"),
        date=date(2026, 5, 10),
        payment_date=date(2026, 5, 11),
        paid_by=marco,
    )
    Expense.objects.create(
        title="Mobili sala",
        supplier=sup_b,
        amount=Decimal("1000.00"),
        date=date(2026, 5, 12),
        payment_date=date(2026, 5, 13),
        paid_by=None,
        category=Expense.Category.MOBILI,
    )
    updated_summary = calculate_expenses_summary()
    payer_names = [item["name"] for item in updated_summary["payer_breakdown"]]
    assert "Marco" in payer_names
    assert "Condivisa" in payer_names
    assert "Da pagare" in payer_names
    assert round(sum(item["percentage"] for item in updated_summary["payer_breakdown"]), 2) == 100.0

    # Per-person deduction shares for Ristrutturazione & Mobili
    assert len(updated_summary["ristrutturazione_person_shares"]) == 2
    assert len(updated_summary["mobili_person_shares"]) == 2
    assert updated_summary["ristrutturazione_person_shares"][0]["name"] == giulia.name
    assert updated_summary["ristrutturazione_person_shares"][1]["name"] == marco.name

    page_html = client.get(reverse("expenses")).content.decode()
    assert "Detrazione per persona" in page_html
    assert "€/anno" in page_html
    assert 'hx-indicator="#expense-save-indicator"' in page_html
    assert 'id="expense-save-indicator"' in page_html
    assert "ph-hammer" in page_html
    assert "ph-armchair" in page_html
    assert 'id="pay-expense-modal"' in page_html
    assert "Segna pagata" not in page_html
    assert "chart.umd.min.js" in page_html
    assert 'id="expenses-chart-data"' in page_html
    assert 'x-ref="canvas"' in page_html
    assert 'viewBox="0 0 42 42"' not in page_html
    assert updated_summary["chart_data"]["supplier"]
    assert updated_summary["chart_data"]["payer"]


@pytest.mark.django_db
def test_expense_creation_requires_documents_and_mark_paid_with_receipt(client, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    marco = Person.objects.create(name="Marco")

    # 1. Missing invoice_file is rejected
    res_no_inv = client.post(
        reverse("expense_create"),
        data={
            "title": "Pittura",
            "amount": "500.00",
            "date": "2026-05-01",
            "category": Expense.Category.RISTRUTTURAZIONE,
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_no_inv.status_code == 200
    assert Expense.objects.count() == 0

    # 2. Paid expense without payment_date or receipt_file is rejected
    res_no_receipt = client.post(
        reverse("expense_create"),
        data={
            "title": "Pittura",
            "amount": "500.00",
            "date": "2026-05-01",
            "is_paid": "on",
            "category": Expense.Category.RISTRUTTURAZIONE,
            "invoice_file": SimpleUploadedFile(
                "inv.pdf", b"%PDF-1.4", content_type="application/pdf"
            ),
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_no_receipt.status_code == 200
    assert Expense.objects.count() == 0

    # 3. Unpaid expense with invoice_file succeeds and creates 1 FATTURA document
    res_unpaid = client.post(
        reverse("expense_create"),
        data={
            "title": "Pittura",
            "amount": "500.00",
            "date": "2026-05-01",
            "category": Expense.Category.RISTRUTTURAZIONE,
            "invoice_file": SimpleUploadedFile(
                "inv.pdf", b"%PDF-1.4", content_type="application/pdf"
            ),
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_unpaid.status_code == 200
    exp = Expense.objects.get(title="Pittura")
    assert exp.is_paid is False
    assert exp.documents.count() == 1
    assert exp.documents.first().category == Document.Category.FATTURA

    # 4. Marking paid without receipt_file fails
    res_mark_missing = client.post(
        reverse("expense_mark_paid", args=[exp.pk]),
        data={"payment_date": "2026-05-10", "paid_by": str(marco.pk)},
        HTTP_HX_REQUEST="true",
    )
    assert res_mark_missing.status_code == 200
    exp.refresh_from_db()
    assert exp.is_paid is False
    assert "ricevuta" in res_mark_missing.content.decode().lower()

    # 5. Marking paid with receipt_file succeeds and creates BONIFICO document
    res_mark_ok = client.post(
        reverse("expense_mark_paid", args=[exp.pk]),
        data={
            "payment_date": "2026-05-10",
            "paid_by": str(marco.pk),
            "receipt_file": SimpleUploadedFile(
                "bon.pdf", b"%PDF-1.4", content_type="application/pdf"
            ),
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_mark_ok.status_code == 200
    exp.refresh_from_db()
    assert exp.is_paid is True
    assert exp.paid_by == marco
    assert exp.documents.count() == 2
    assert set(exp.documents.values_list("category", flat=True)) == {
        Document.Category.FATTURA,
        Document.Category.BONIFICO,
    }


@pytest.mark.django_db
@time_machine.travel("2026-06-15")
def test_decoupled_payment_and_deduction_beneficiary(client, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    marco = Person.objects.create(name="Marco")
    giulia = Person.objects.create(name="Giulia")

    # Jointly paid expense (paid_by=None) deducted 100% by Marco
    res_create = client.post(
        reverse("expense_create"),
        data={
            "title": "Infissi",
            "amount": "10000.00",
            "date": "2026-06-10",
            "category": Expense.Category.RISTRUTTURAZIONE,
            "is_paid": "on",
            "payment_date": "2026-06-15",
            "paid_by": "",
            "deducted_by": str(marco.pk),
            "invoice_file": SimpleUploadedFile(
                "infissi.pdf", b"%PDF-1.4", content_type="application/pdf"
            ),
            "receipt_file": SimpleUploadedFile(
                "bon_infissi.pdf", b"%PDF-1.4", content_type="application/pdf"
            ),
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_create.status_code == 200
    exp = Expense.objects.get(title="Infissi")
    assert exp.paid_by is None
    assert exp.deducted_by == marco
    assert exp.deduction_label == "Marco"
    assert "Detr.: Marco" in res_create.content.decode()

    summary = calculate_expenses_summary()
    shares_by_name = {s["name"]: s for s in summary["ristrutturazione_person_shares"]}
    assert shares_by_name["Marco"]["total_refund"] == Decimal("5000.00")
    assert shares_by_name["Marco"]["annual_refund"] == Decimal("500.00")
    assert shares_by_name["Giulia"]["total_refund"] == Decimal("0.00")
    assert shares_by_name["Giulia"]["annual_refund"] == Decimal("0.00")

    balances_by_name = {b["person"].name: b for b in summary["people_balances"]}
    assert balances_by_name["Marco"]["direct_paid"] == Decimal("0.00")
    assert balances_by_name["Marco"]["gross_share"] == Decimal("5000.00")
    assert balances_by_name["Marco"]["net_share"] == Decimal("0.00")
    assert balances_by_name["Marco"]["balance"] == Decimal("0.00")
    assert balances_by_name["Giulia"]["direct_paid"] == Decimal("0.00")
    assert balances_by_name["Giulia"]["gross_share"] == Decimal("5000.00")
    assert balances_by_name["Giulia"]["net_share"] == Decimal("5000.00")
    assert balances_by_name["Giulia"]["balance"] == Decimal("0.00")
    assert summary["settlements"] == []

    # Unpaid expense marked paid with single-person deduction for Giulia
    unpaid = Expense.objects.create(
        title="Divano",
        amount=Decimal("2000.00"),
        date=date(2026, 6, 12),
        category=Expense.Category.MOBILI,
    )
    assert unpaid.deduction_label == "Condivisa"
    res_pay = client.post(
        reverse("expense_mark_paid", args=[unpaid.pk]),
        data={
            "payment_date": "2026-06-15",
            "paid_by": "",
            "deducted_by": str(giulia.pk),
            "receipt_file": SimpleUploadedFile(
                "bon_divano.pdf", b"%PDF-1.4", content_type="application/pdf"
            ),
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_pay.status_code == 200
    unpaid.refresh_from_db()
    assert unpaid.deducted_by == giulia

    summary2 = calculate_expenses_summary()
    mobili_shares = {s["name"]: s for s in summary2["mobili_person_shares"]}
    assert mobili_shares["Giulia"]["total_refund"] == Decimal("1000.00")
    assert mobili_shares["Marco"]["total_refund"] == Decimal("0.00")


@pytest.mark.django_db
def test_expense_delete_removes_linked_documents_and_files(client, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    expense = Expense.objects.create(
        title="Impianto termico",
        amount=Decimal("1500.00"),
        date=date(2026, 6, 1),
        payment_date=date(2026, 6, 2),
    )
    inv_doc = Document.objects.create(
        title="Fattura — Impianto termico",
        category=Document.Category.FATTURA,
        file=SimpleUploadedFile("inv_del.pdf", b"%PDF-1.4", content_type="application/pdf"),
        linked_expense=expense,
    )
    bon_doc = Document.objects.create(
        title="Bonifico — Impianto termico",
        category=Document.Category.BONIFICO,
        file=SimpleUploadedFile("bon_del.pdf", b"%PDF-1.4", content_type="application/pdf"),
        linked_expense=expense,
    )
    inv_path = Path(inv_doc.file.path)
    bon_path = Path(bon_doc.file.path)
    assert inv_path.exists()
    assert bon_path.exists()

    res = client.post(
        reverse("expense_delete", args=[expense.pk]),
        HTTP_HX_REQUEST="true",
    )
    assert res.status_code == 200
    assert not Expense.objects.filter(pk=expense.pk).exists()
    assert not Document.objects.filter(pk__in=[inv_doc.pk, bon_doc.pk]).exists()
    assert not inv_path.exists()
    assert not bon_path.exists()


@pytest.mark.django_db
def test_cleanup_unlinked_documents_command(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path

    # Empty state
    out_empty = StringIO()
    call_command("cleanup_unlinked_documents", stdout=out_empty)
    assert "Nessun documento scollegato" in out_empty.getvalue()

    expense = Expense.objects.create(
        title="Infissi",
        amount=Decimal("1000.00"),
        date=date(2026, 6, 1),
    )
    linked_inv = Document.objects.create(
        title="Fattura collegata",
        category=Document.Category.FATTURA,
        file=SimpleUploadedFile("linked.pdf", b"%PDF-1.4", content_type="application/pdf"),
        linked_expense=expense,
    )
    unlinked_other = Document.objects.create(
        title="Preventivo",
        category=Document.Category.PREVENTIVO,
        file=SimpleUploadedFile("prev.pdf", b"%PDF-1.4", content_type="application/pdf"),
        linked_expense=None,
    )
    unlinked_inv = Document.objects.create(
        title="Fattura orfana",
        category=Document.Category.FATTURA,
        file=SimpleUploadedFile("orphan_inv.pdf", b"%PDF-1.4", content_type="application/pdf"),
        linked_expense=None,
    )
    unlinked_bon = Document.objects.create(
        title="Bonifico orfano",
        category=Document.Category.BONIFICO,
        file=SimpleUploadedFile("orphan_bon.pdf", b"%PDF-1.4", content_type="application/pdf"),
        linked_expense=None,
    )

    orphan_inv_path = Path(unlinked_inv.file.path)
    orphan_bon_path = Path(unlinked_bon.file.path)
    linked_path = Path(linked_inv.file.path)
    other_path = Path(unlinked_other.file.path)

    # Dry run does not delete anything
    out_dry = StringIO()
    call_command("cleanup_unlinked_documents", dry_run=True, stdout=out_dry)
    dry_text = out_dry.getvalue()
    assert "[DRY RUN]" in dry_text
    assert "Fattura orfana" in dry_text
    assert "Bonifico orfano" in dry_text
    assert Document.objects.filter(pk__in=[unlinked_inv.pk, unlinked_bon.pk]).count() == 2
    assert orphan_inv_path.exists()
    assert orphan_bon_path.exists()

    # Actual run deletes only unlinked FATTURA and BONIFICO
    out_run = StringIO()
    call_command("cleanup_unlinked_documents", stdout=out_run)
    assert "Eliminati 2 documenti scollegati." in out_run.getvalue()
    assert not Document.objects.filter(pk__in=[unlinked_inv.pk, unlinked_bon.pk]).exists()
    assert not orphan_inv_path.exists()
    assert not orphan_bon_path.exists()
    assert Document.objects.filter(pk=linked_inv.pk).exists()
    assert Document.objects.filter(pk=unlinked_other.pk).exists()
    assert linked_path.exists()
    assert other_path.exists()


@pytest.mark.django_db
def test_expense_update_all_fields_and_replace_documents(client, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    marco = Person.objects.create(name="Marco")
    giulia = Person.objects.create(name="Giulia")
    sup1 = Supplier.objects.create(name="Fornitore 1")
    sup2 = Supplier.objects.create(name="Fornitore 2")
    acc1 = Account.objects.create(name="Conto 1")
    acc2 = Account.objects.create(name="Conto 2")

    # Create initial paid expense with invoice and receipt
    res_create = client.post(
        reverse("expense_create"),
        data={
            "title": "Lavori iniziali",
            "invoice_number": "FT-001",
            "supplier": str(sup1.pk),
            "amount": "1000.00",
            "date": "2026-05-01",
            "category": Expense.Category.RISTRUTTURAZIONE,
            "is_paid": "on",
            "payment_date": "2026-05-05",
            "paid_by": str(marco.pk),
            "deducted_by": str(marco.pk),
            "payment_account": str(acc1.pk),
            "notes": "Nota iniziale",
            "invoice_file": SimpleUploadedFile(
                "ft_old.pdf", b"old-inv", content_type="application/pdf"
            ),
            "receipt_file": SimpleUploadedFile(
                "bon_old.pdf", b"old-bon", content_type="application/pdf"
            ),
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_create.status_code == 200
    assert 'id="edit-expense-modal"' in res_create.content.decode()
    expense = Expense.objects.get(title="Lavori iniziali")
    old_inv_doc = expense.documents.get(category=Document.Category.FATTURA)
    old_bon_doc = expense.documents.get(category=Document.Category.BONIFICO)
    old_inv_path = Path(old_inv_doc.file.path)
    old_bon_path = Path(old_bon_doc.file.path)

    # 1. Update all parameters without uploading new files -> keeps files & updates metadata
    res_edit_meta = client.post(
        reverse("expense_update", args=[expense.pk]),
        data={
            "title": "Lavori aggiornati",
            "invoice_number": "FT-002",
            "supplier": str(sup2.pk),
            "amount": "1250.50",
            "date": "2026-05-10",
            "category": Expense.Category.MOBILI,
            "is_paid": "on",
            "payment_date": "2026-05-15",
            "paid_by": str(giulia.pk),
            "deducted_by": str(giulia.pk),
            "payment_account": str(acc2.pk),
            "notes": "Nota aggiornata",
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_edit_meta.status_code == 200
    expense.refresh_from_db()
    assert expense.title == "Lavori aggiornati"
    assert expense.invoice_number == "FT-002"
    assert expense.supplier == sup2
    assert expense.amount == Decimal("1250.50")
    assert expense.date == date(2026, 5, 10)
    assert expense.category == Expense.Category.MOBILI
    assert expense.payment_date == date(2026, 5, 15)
    assert expense.paid_by == giulia
    assert expense.deducted_by == giulia
    assert expense.payment_account == acc2
    assert expense.notes == "Nota aggiornata"

    old_inv_doc.refresh_from_db()
    old_bon_doc.refresh_from_db()
    assert old_inv_doc.title == "Fattura — Lavori aggiornati"
    assert old_inv_doc.amount == Decimal("1250.50")
    assert old_bon_doc.title == "Bonifico — Lavori aggiornati"
    assert old_inv_path.exists()
    assert old_bon_path.exists()

    # 2. Replace both uploaded files -> old files deleted, new files stored
    res_replace = client.post(
        reverse("expense_update", args=[expense.pk]),
        data={
            "title": "Lavori aggiornati",
            "invoice_number": "FT-002",
            "supplier": str(sup2.pk),
            "amount": "1250.50",
            "date": "2026-05-10",
            "category": Expense.Category.MOBILI,
            "is_paid": "on",
            "payment_date": "2026-05-15",
            "paid_by": str(giulia.pk),
            "deducted_by": str(giulia.pk),
            "payment_account": str(acc2.pk),
            "notes": "Nota aggiornata",
            "invoice_file": SimpleUploadedFile(
                "ft_new.pdf", b"new-inv", content_type="application/pdf"
            ),
            "receipt_file": SimpleUploadedFile(
                "bon_new.pdf", b"new-bon", content_type="application/pdf"
            ),
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_replace.status_code == 200
    old_inv_doc.refresh_from_db()
    old_bon_doc.refresh_from_db()
    assert not old_inv_path.exists()
    assert not old_bon_path.exists()
    assert Path(old_inv_doc.file.path).read_bytes() == b"new-inv"
    assert Path(old_bon_doc.file.path).read_bytes() == b"new-bon"

    # 3. Revert paid expense to unpaid -> clears payment fields and deletes receipt doc & file
    new_bon_path = Path(old_bon_doc.file.path)
    res_unpay = client.post(
        reverse("expense_update", args=[expense.pk]),
        data={
            "title": "Lavori aggiornati",
            "amount": "1250.50",
            "date": "2026-05-10",
            "category": Expense.Category.MOBILI,
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_unpay.status_code == 200
    expense.refresh_from_db()
    assert expense.is_paid is False
    assert expense.payment_date is None
    assert expense.paid_by is None
    assert expense.payment_account is None
    assert not expense.documents.filter(category=Document.Category.BONIFICO).exists()
    assert not new_bon_path.exists()

    # 4. Invalid edit (marking paid without receipt when none exists) returns error
    res_invalid = client.post(
        reverse("expense_update", args=[expense.pk]),
        data={
            "title": "Lavori aggiornati",
            "amount": "1250.50",
            "date": "2026-05-10",
            "category": Expense.Category.MOBILI,
            "is_paid": "on",
            "payment_date": "2026-05-20",
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_invalid.status_code == 200
    assert "ricevuta" in res_invalid.content.decode().lower()

    # 5. Editing an expense with no invoice doc creates one when invoice_file is uploaded
    bare_expense = Expense.objects.create(
        title="Spesa senza doc",
        amount=Decimal("200.00"),
        date=date(2026, 6, 1),
    )
    res_add_doc = client.post(
        reverse("expense_update", args=[bare_expense.pk]),
        data={
            "title": "Spesa con doc",
            "amount": "200.00",
            "date": "2026-06-01",
            "category": Expense.Category.RISTRUTTURAZIONE,
            "invoice_file": SimpleUploadedFile(
                "added.pdf", b"added-inv", content_type="application/pdf"
            ),
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_add_doc.status_code == 200
    assert bare_expense.documents.filter(category=Document.Category.FATTURA).exists()
