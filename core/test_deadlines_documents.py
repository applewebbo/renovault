from datetime import date
from decimal import Decimal

import pytest
import time_machine
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from core.models import Deadline, Document, Expense, Person


@pytest.mark.django_db
@time_machine.travel("2026-12-10")
def test_deadline_overdue_and_toggle_htmx(client):
    res_create = client.post(
        reverse("deadline_create"),
        data={
            "title": "Saldo idraulico",
            "due_date": "2026-12-01",
            "category": Deadline.Category.PAGAMENTO,
            "amount": "1500.00",
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_create.status_code == 200
    deadline = Deadline.objects.get(title="Saldo idraulico")
    assert deadline.is_overdue is True
    assert deadline.is_completed is False
    assert "Saldo idraulico" in res_create.content.decode()

    # Toggle completed
    res_toggle = client.post(
        reverse("deadline_toggle", args=[deadline.pk]),
        HTTP_HX_REQUEST="true",
    )
    assert res_toggle.status_code == 200
    deadline.refresh_from_db()
    assert deadline.is_completed is True
    assert deadline.is_overdue is False


@pytest.mark.django_db
def test_deadline_list_invalid_and_delete(client):
    deadline = Deadline.objects.create(
        title="Consegna CILA",
        due_date=date(2027, 1, 15),
        category=Deadline.Category.PRATICA,
    )
    assert "Consegna CILA" in str(deadline)

    res_page = client.get(reverse("deadlines"))
    assert res_page.status_code == 200
    assert "Consegna CILA" in res_page.content.decode()

    res_invalid = client.post(
        reverse("deadline_create"),
        data={"title": ""},
        HTTP_HX_REQUEST="true",
    )
    assert res_invalid.status_code == 200

    res_del = client.post(
        reverse("deadline_delete", args=[deadline.pk]),
        HTTP_HX_REQUEST="true",
    )
    assert res_del.status_code == 200
    assert not Deadline.objects.filter(pk=deadline.pk).exists()
    del_html = res_del.content.decode()
    assert 'id="deadlines-workspace"' in del_html
    assert "Consegna CILA" not in del_html


@pytest.mark.django_db
@time_machine.travel("2026-12-10")
def test_document_upload_list_and_delete(client, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path

    res_get = client.get(reverse("documents"))
    assert 'value="2026-12-10"' in res_get.content.decode()

    upload = SimpleUploadedFile(
        "cila.pdf", b"%PDF-1.4 test content", content_type="application/pdf"
    )
    res_upload = client.post(
        reverse("document_create"),
        data={
            "title": "CILA protocollata",
            "category": Document.Category.PRATICA,
            "document_date": "2026-12-05",
            "file": upload,
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_upload.status_code == 200
    doc = Document.objects.get(title="CILA protocollata")
    assert doc.filename == "cila.pdf"
    assert doc.file_extension == "PDF"
    assert "CILA protocollata" in str(doc)

    res_page = client.get(reverse("documents"))
    assert res_page.status_code == 200
    page_html = res_page.content.decode()
    assert "CILA protocollata" in page_html
    assert "ph-eye" in page_html
    assert "ph-download-simple" in page_html
    assert "ph-share-network" in page_html
    assert "shareDocument(" in page_html
    assert "ph-trash" in page_html
    assert "btn-soft btn-error" in page_html
    assert "lg:grid-cols-12" not in page_html
    assert ">Locale<" not in page_html
    assert ">Apri<" not in page_html
    assert ">Elimina<" not in page_html

    res_invalid = client.post(
        reverse("document_create"),
        data={"title": ""},
        HTTP_HX_REQUEST="true",
    )
    assert res_invalid.status_code == 200

    # Non-HTMX redirect
    res_redirect = client.post(
        reverse("deadline_create"),
        data={
            "title": "Acconto",
            "due_date": "2027-02-01",
            "category": Deadline.Category.PAGAMENTO,
        },
    )
    assert res_redirect.status_code == 302
    assert res_redirect["Location"] == reverse("deadlines")

    upload_redirect = SimpleUploadedFile("prev.pdf", b"%PDF-1.4", content_type="application/pdf")
    res_doc_redirect = client.post(
        reverse("document_create"),
        data={
            "title": "Preventivo 1",
            "category": Document.Category.PREVENTIVO,
            "document_date": "2026-12-06",
            "file": upload_redirect,
        },
    )
    assert res_doc_redirect.status_code == 302
    assert res_doc_redirect["Location"] == reverse("documents")

    res_del = client.post(
        reverse("document_delete", args=[doc.pk]),
        HTTP_HX_REQUEST="true",
    )
    assert res_del.status_code == 200
    assert not Document.objects.filter(pk=doc.pk).exists()
    del_html = res_del.content.decode()
    assert 'id="documents-workspace"' in del_html
    assert "CILA protocollata" not in del_html


@pytest.mark.django_db
@time_machine.travel("2026-12-10")
def test_document_page_blocks_expense_docs_and_shows_disclaimer(client, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path

    # Existing invoice & transfer docs (e.g. from expenses) are still shown in archive
    Document.objects.create(
        title="Fattura Edilizia",
        category=Document.Category.FATTURA,
        document_date=date(2026, 11, 30),
        amount=Decimal("1250.00"),
        file=SimpleUploadedFile("ft.pdf", b"%PDF-1.4", content_type="application/pdf"),
    )
    Document.objects.create(
        title="Bonifico Edilizia",
        category=Document.Category.BONIFICO,
        document_date=date(2026, 12, 1),
        amount=Decimal("1250.00"),
        file=SimpleUploadedFile("bon.pdf", b"%PDF-1.4", content_type="application/pdf"),
    )

    res_get = client.get(reverse("documents"))
    assert res_get.status_code == 200
    html = res_get.content.decode()
    assert "Fattura Edilizia" in html
    assert "Bonifico Edilizia" in html
    assert "pagina Spese" in html or "Spese" in html
    assert '<option value="fattura">' not in html
    assert '<option value="bonifico">' not in html

    # Attempting to POST category=fattura or category=bonifico is rejected
    for forbidden in (Document.Category.FATTURA, Document.Category.BONIFICO):
        res_bad = client.post(
            reverse("document_create"),
            data={
                "title": "Tentativo",
                "category": forbidden,
                "document_date": "2026-12-10",
                "file": SimpleUploadedFile("x.pdf", b"%PDF-1.4", content_type="application/pdf"),
            },
            HTTP_HX_REQUEST="true",
        )
        assert res_bad.status_code == 200
        assert not Document.objects.filter(title="Tentativo").exists()


@pytest.mark.django_db
@time_machine.travel("2026-12-10")
def test_document_invoice_pay_creates_expense(client, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    marco = Person.objects.create(name="Marco")

    upload = SimpleUploadedFile("fattura_63.pdf", b"%PDF-1.4", content_type="application/pdf")
    doc = Document.objects.create(
        title="63/001 EDIL COLOR SRL",
        category=Document.Category.FATTURA,
        document_date=date(2026, 11, 30),
        amount=Decimal("1250.00"),
        file=upload,
    )
    assert doc.amount == Decimal("1250.00")

    res_pay = client.post(
        reverse("document_pay", args=[doc.pk]),
        data={
            "payment_date": "2026-12-10",
            "paid_by": str(marco.pk),
            "category": Expense.Category.RISTRUTTURAZIONE,
        },
        HTTP_HX_REQUEST="true",
    )
    assert res_pay.status_code == 200
    pay_html = res_pay.content.decode()
    assert "bg-success text-success-content" in pay_html
    assert "ph-check" in pay_html
    assert "Fattura pagata" in pay_html
    assert "Pagata — vai alle spese" not in pay_html
    assert ">Pagata<" not in pay_html
    doc.refresh_from_db()
    assert doc.linked_expense is not None
    assert doc.linked_expense.amount == Decimal("1250.00")
    assert doc.linked_expense.paid_by == marco
    assert doc.linked_expense.payment_date == date(2026, 12, 10)

    # Calling pay again does not create a duplicate expense
    client.post(
        reverse("document_pay", args=[doc.pk]),
        data={"payment_date": "2026-12-10"},
        HTTP_HX_REQUEST="true",
    )
    assert Expense.objects.count() == 1
