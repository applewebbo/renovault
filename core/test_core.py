import importlib

import pytest
from django.urls import reverse

import core.urls


@pytest.mark.django_db
def test_home_renders_dashboard_and_vendored_assets(client):
    response = client.get(reverse("home"))

    assert response.status_code == 200
    content = response.content.decode()
    assert "Renovault" in content
    assert "css/tailwind.css" in content
    assert "vendor/js/alpine.min.js" in content
    assert "django_htmx" in content or "htmx" in content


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
