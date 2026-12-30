import socket
import threading
from http import HTTPStatus

import pytest

import desktop_app


def test_ensure_data_dir_creates_structure_and_preserves_secret_key(tmp_path, monkeypatch):
    monkeypatch.delenv("DJANGO_SECRET_KEY", raising=False)
    monkeypatch.delenv("RENOVAULT_DATA_DIR", raising=False)

    data_dir = tmp_path / "renovault_data"
    result = desktop_app.ensure_data_dir(data_dir)

    assert result == data_dir
    assert (data_dir / "media").is_dir()
    secret_file = data_dir / "secret_key"
    assert secret_file.is_file()
    first_key = secret_file.read_text(encoding="utf-8").strip()
    assert len(first_key) >= 32
    assert (secret_file.stat().st_mode & 0o777) == 0o600

    # Calling again must preserve the existing secret key
    desktop_app.ensure_data_dir(data_dir)
    assert secret_file.read_text(encoding="utf-8").strip() == first_key


def test_find_free_port_skips_occupied_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen(1)
        busy_port = occupied.getsockname()[1]

        chosen = desktop_app.find_free_port("127.0.0.1", start_port=busy_port, max_tries=10)
        assert chosen != busy_port
        assert busy_port < chosen < busy_port + 10


def test_find_free_port_raises_when_all_ports_busy():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen(1)
        busy_port = occupied.getsockname()[1]

        with pytest.raises(RuntimeError, match="No free port"):
            desktop_app.find_free_port("127.0.0.1", start_port=busy_port, max_tries=1)


def _call_wsgi(app, path: str) -> tuple[str, list[tuple[str, str]], bytes]:
    captured: dict[str, object] = {}

    def start_response(status, headers, exc_info=None):
        captured["status"] = status
        captured["headers"] = headers

    body = b"".join(app({"REQUEST_METHOD": "GET", "PATH_INFO": path}, start_response))
    return str(captured["status"]), list(captured["headers"]), body  # type: ignore[arg-type]


def test_media_files_handler_serves_blocks_traversal_and_delegates(tmp_path):
    media_root = tmp_path / "media"
    media_root.mkdir()
    sample = media_root / "invoice.txt"
    sample.write_text("hello pdf", encoding="utf-8")
    (tmp_path / "secret_key").write_text("top-secret", encoding="utf-8")

    def inner_app(environ, start_response):
        start_response("200 OK", [("Content-Type", "text/plain")])
        return [b"inner"]

    handler = desktop_app.MediaFilesHandler(inner_app, media_root=media_root, media_url="/media/")

    status, _, body = _call_wsgi(handler, "/media/invoice.txt")
    assert status.startswith(str(HTTPStatus.OK.value))
    assert body == b"hello pdf"

    status_404, _, _ = _call_wsgi(handler, "/media/missing.txt")
    assert status_404.startswith(str(HTTPStatus.NOT_FOUND.value))

    status_trav, _, _ = _call_wsgi(handler, "/media/../secret_key")
    assert status_trav.startswith(str(HTTPStatus.NOT_FOUND.value))

    status_inner, _, body_inner = _call_wsgi(handler, "/scadenze/")
    assert status_inner.startswith(str(HTTPStatus.OK.value))
    assert body_inner == b"inner"


def test_wait_for_server_ready_and_timeout():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]

        def accept_once():
            conn, _ = srv.accept()
            conn.close()

        t = threading.Thread(target=accept_once, daemon=True)
        t.start()
        assert desktop_app.wait_for_server("127.0.0.1", port, timeout=1.0) is True
        t.join(timeout=1.0)

    # Closed port should time out cleanly
    assert desktop_app.wait_for_server("127.0.0.1", port, timeout=0.05) is False


def test_request_shutdown_destroys_windows(monkeypatch):
    class FakeWindow:
        def __init__(self):
            self.destroyed = False

        def destroy(self):
            self.destroyed = True

    win = FakeWindow()
    monkeypatch.setattr(desktop_app.webview, "windows", [win])

    desktop_app.request_shutdown()
    assert win.destroyed is True


def test_build_wsgi_app_returns_media_handler(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    app = desktop_app.build_wsgi_app()
    assert isinstance(app, desktop_app.MediaFilesHandler)


def test_main_starts_server_and_opens_window(tmp_path, monkeypatch):
    import django
    import waitress
    from django.core import management

    monkeypatch.setenv("RENOVAULT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(django, "setup", lambda: None)
    monkeypatch.setattr(management, "call_command", lambda *a, **kw: None)
    monkeypatch.setattr(desktop_app, "find_free_port", lambda: 8123)
    monkeypatch.setattr(desktop_app, "build_wsgi_app", lambda: lambda e, sr: [b"ok"])
    monkeypatch.setattr(waitress, "serve", lambda *a, **kw: None)
    monkeypatch.setattr(desktop_app, "wait_for_server", lambda *a, **kw: True)

    created = {}
    started = {"called": False, "func": None}

    def fake_create_window(title, url, **kwargs):
        created["title"] = title
        created["url"] = url

    def fake_start(func=None, **_kwargs):
        started["called"] = True
        started["func"] = func

    monkeypatch.setattr(desktop_app.webview, "create_window", fake_create_window)
    monkeypatch.setattr(desktop_app.webview, "start", fake_start)

    import core.updater

    monkeypatch.setattr(core.updater, "check_for_update", lambda: None)

    desktop_app.main()
    assert created == {"title": "Renovault", "url": "http://127.0.0.1:8123"}
    assert started == {"called": True, "func": desktop_app.set_macos_dock_icon}


def test_main_raises_when_server_times_out(tmp_path, monkeypatch):
    import django
    import waitress
    from django.core import management

    monkeypatch.setenv("RENOVAULT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(django, "setup", lambda: None)
    monkeypatch.setattr(management, "call_command", lambda *a, **kw: None)
    monkeypatch.setattr(desktop_app, "find_free_port", lambda: 8124)
    monkeypatch.setattr(desktop_app, "build_wsgi_app", lambda: lambda e, sr: [b"ok"])
    monkeypatch.setattr(waitress, "serve", lambda *a, **kw: None)
    monkeypatch.setattr(desktop_app, "wait_for_server", lambda *a, **kw: False)

    with pytest.raises(RuntimeError, match="failed to start"):
        desktop_app.main()


def test_resolve_dock_icon_path(tmp_path, monkeypatch):
    monkeypatch.delenv("RENOVAULT_APP_BUNDLE", raising=False)
    fallback = desktop_app.resolve_dock_icon_path()
    assert fallback is not None
    assert fallback.name == "app-icon.png"

    bundle = tmp_path / "Renovault.app"
    icon = bundle / "Contents" / "Resources" / "AppIcon.icns"
    icon.parent.mkdir(parents=True)
    icon.write_bytes(b"icns")
    monkeypatch.setenv("RENOVAULT_APP_BUNDLE", str(bundle))
    assert desktop_app.resolve_dock_icon_path() == icon


def test_set_macos_dock_icon_sets_nsapplication_image(tmp_path, monkeypatch):
    import sys
    import types

    # No-op when no icon path
    desktop_app.set_macos_dock_icon(tmp_path / "missing.icns")

    icon = tmp_path / "AppIcon.icns"
    icon.write_bytes(b"icns")

    called = {}

    class FakeApp:
        def setApplicationIconImage_(self, img):
            called["image"] = img

    class FakeNSImageAlloc:
        def initWithContentsOfFile_(self, path):
            called["path"] = path
            return "fake-nsimage"

    class FakeNSImage:
        @staticmethod
        def alloc():
            return FakeNSImageAlloc()

    class FakeNSApplication:
        @staticmethod
        def sharedApplication():
            return FakeApp()

    fake_appkit = types.SimpleNamespace(
        NSApplication=FakeNSApplication,
        NSImage=FakeNSImage,
    )
    monkeypatch.setitem(sys.modules, "AppKit", fake_appkit)

    desktop_app.set_macos_dock_icon(icon)
    assert called == {"path": str(icon), "image": "fake-nsimage"}
