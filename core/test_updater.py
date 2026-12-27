import json
import threading
import zipfile
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
import time_machine
from django.test import Client
from django.urls import reverse

from core import updater


def _start_test_server(handler_cls):
    server = HTTPServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_port}"


def _make_valid_app_zip(zip_path: Path) -> None:
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("Renovault.app/Contents/Info.plist", "<plist/>")
        zf.writestr("Renovault.app/Contents/MacOS/Renovault", "#!/bin/bash\necho ok\n")


def test_parse_version():
    assert updater.parse_version("2026.2") > updater.parse_version("2026.1")
    assert updater.parse_version("v2026.2.1") > updater.parse_version("2026.2")
    assert updater.parse_version("v2026.1") == updater.parse_version("2026.1")
    assert updater.parse_version("non-numeric") == ()


def test_check_for_update_detects_newer_release_and_caches(tmp_path):
    calls = {"count": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            calls["count"] += 1
            payload = {
                "tag_name": "2026.9",
                "html_url": "https://github.com/applewebbo/renovault/releases/tag/2026.9",
                "assets": [
                    {
                        "name": "Renovault-macOS.zip",
                        "browser_download_url": "http://127.0.0.1/Renovault-macOS.zip",
                    }
                ],
            }
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            return

    server, base_url = _start_test_server(Handler)
    try:
        t0 = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
        with time_machine.travel(t0, tick=False) as traveller:
            info = updater.check_for_update(
                current_version="2026.1",
                data_dir=tmp_path,
                api_url=f"{base_url}/releases/latest",
            )
            assert info is not None
            assert info.update_available is True
            assert info.latest_version == "2026.9"
            assert info.download_url == "http://127.0.0.1/Renovault-macOS.zip"
            assert calls["count"] == 1

            # Cached within TTL -> no extra HTTP call
            cached = updater.check_for_update(
                current_version="2026.1",
                data_dir=tmp_path,
                api_url=f"{base_url}/releases/latest",
            )
            assert cached is not None
            assert cached.latest_version == "2026.9"
            assert calls["count"] == 1

            # Advance past 6h TTL -> refreshes
            traveller.move_to(t0 + timedelta(hours=7))
            refreshed = updater.check_for_update(
                current_version="2026.9",
                data_dir=tmp_path,
                api_url=f"{base_url}/releases/latest",
            )
            assert refreshed is not None
            assert refreshed.update_available is False
            assert calls["count"] == 2
    finally:
        server.shutdown()


def test_check_for_update_offline_returns_none(tmp_path):
    info = updater.check_for_update(
        current_version="2026.1",
        data_dir=tmp_path,
        api_url="http://127.0.0.1:9/unreachable",
        timeout=0.1,
    )
    assert info is None


def test_download_and_stage_update_valid_and_invalid(tmp_path):
    valid_zip = tmp_path / "valid.zip"
    _make_valid_app_zip(valid_zip)
    bad_zip = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("Other.txt", "nope")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            data = valid_zip.read_bytes() if self.path == "/valid.zip" else bad_zip.read_bytes()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format, *args):
            return

    server, base_url = _start_test_server(Handler)
    try:
        staging_root = tmp_path / "updates"
        staged_app = updater.download_and_stage_update(
            f"{base_url}/valid.zip",
            staging_root=staging_root,
        )
        assert staged_app.is_dir()
        assert (staged_app / "Contents" / "MacOS" / "Renovault").is_file()

        with pytest.raises(updater.UpdateError, match="Renovault.app"):
            updater.download_and_stage_update(
                f"{base_url}/bad.zip",
                staging_root=staging_root,
            )
    finally:
        server.shutdown()


def test_build_apply_script_validates_target_and_writes_script(tmp_path):
    staged = tmp_path / "staged" / "Renovault.app"
    (staged / "Contents" / "MacOS").mkdir(parents=True)
    (staged / "Contents" / "MacOS" / "Renovault").write_text("#!/bin/bash\n", encoding="utf-8")

    not_a_bundle = tmp_path / "plain_dir"
    not_a_bundle.mkdir()
    with pytest.raises(updater.UpdateError, match=".app"):
        updater.build_apply_script(staged, not_a_bundle, pid=12345, script_dir=tmp_path)

    target_app = tmp_path / "Applications" / "Renovault.app"
    target_app.mkdir(parents=True)
    script_path = updater.build_apply_script(staged, target_app, pid=12345, script_dir=tmp_path)
    assert script_path.is_file()
    assert script_path.stat().st_mode & 0o111
    content = script_path.read_text(encoding="utf-8")
    assert "12345" in content
    assert str(target_app) in content
    assert "open -n" in content


@pytest.mark.django_db
def test_update_endpoints_and_banner(tmp_path, settings, monkeypatch):
    settings.DATA_DIR = tmp_path
    monkeypatch.delenv("RENOVAULT_APP_BUNDLE", raising=False)

    cache_file = tmp_path / "update_check.json"
    cache_file.write_text(
        json.dumps(
            {
                "checked_at": datetime.now(UTC).isoformat(),
                "latest_version": "2099.1",
                "release_url": "https://github.com/applewebbo/renovault/releases/tag/2099.1",
                "download_url": "https://github.com/applewebbo/renovault/releases/download/2099.1/Renovault-macOS.zip",
            }
        ),
        encoding="utf-8",
    )

    client = Client()
    resp = client.get(reverse("home"))
    assert resp.status_code == 200
    assert "2099.1" in resp.content.decode("utf-8")

    apply_resp = client.post(reverse("update_apply"))
    assert apply_resp.status_code == 400
