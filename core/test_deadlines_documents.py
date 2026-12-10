from datetime import date

import pytest
import time_machine
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from core.models import Deadline, Document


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


@pytest.mark.django_db
def test_document_upload_list_and_delete(client, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path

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
    assert "CILA protocollata" in str(doc)

    res_page = client.get(reverse("documents"))
    assert res_page.status_code == 200
    assert "CILA protocollata" in res_page.content.decode()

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

    upload_redirect = SimpleUploadedFile("fattura.pdf", b"%PDF-1.4", content_type="application/pdf")
    res_doc_redirect = client.post(
        reverse("document_create"),
        data={
            "title": "Fattura 1",
            "category": Document.Category.FATTURA,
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
