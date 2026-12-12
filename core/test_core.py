import importlib
from datetime import date

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

import core.urls
from core.models import Document


@pytest.mark.django_db
def test_home_renders_dashboard_and_vendored_assets(client):
    response = client.get(reverse("home"))

    assert response.status_code == 200
    content = response.content.decode()
    assert "Renovault" in content
    assert "css/tailwind.css" in content
    assert "vendor/js/alpine.min.js" in content
    assert "django_htmx" in content or "htmx" in content
    assert f'href="{reverse("deadlines")}"' in content
    assert "Gestisci scadenze" in content
    assert f'href="{reverse("documents")}"' in content
    assert "Carica documenti" in content


@pytest.mark.django_db
def test_base_footer_displays_version_and_project_info(client, settings):
    content = client.get(reverse("home")).content.decode()
    assert "https://github.com/applewebbo/renovault" in content
    assert "Codice sorgente" in content
    assert f"v{settings.APP_VERSION}" in content


@pytest.mark.django_db
def test_home_shows_last_5_documents_excluding_bonifici(client, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    for day in range(1, 7):
        Document.objects.create(
            title=f"Doc {day}",
            category=Document.Category.FATTURA,
            document_date=date(2026, 6, day),
            file=SimpleUploadedFile(f"doc{day}.pdf", b"%PDF-1.4", content_type="application/pdf"),
        )
    Document.objects.create(
        title="Bonifico Escluso",
        category=Document.Category.BONIFICO,
        document_date=date(2026, 6, 10),
        file=SimpleUploadedFile("bon.pdf", b"%PDF-1.4", content_type="application/pdf"),
    )

    content = client.get(reverse("home")).content.decode()
    assert "Bonifico Escluso" not in content
    for day in range(2, 7):
        assert f"Doc {day}" in content
    assert "Doc 1" not in content


def test_well_known_change_password_redirects(client):
    response = client.get("/.well-known/change-password")

    assert response.status_code == 302
    assert response["Location"] == reverse("password_change")


def test_debug_serves_media_urls(settings):
    settings.DEBUG = True
    importlib.reload(core.urls)
    assert any(
        pattern.pattern.regex.pattern.startswith("^media/") for pattern in core.urls.urlpatterns
    )
    settings.DEBUG = False
    importlib.reload(core.urls)
