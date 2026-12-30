"""Desktop launcher for Renovault using pywebview and waitress."""

from __future__ import annotations

import mimetypes
import os
import secrets
import socket
import threading
import time
from pathlib import Path
from urllib.parse import unquote

import webview

DEFAULT_DATA_DIR = Path.home() / ".renovault"


def ensure_data_dir(data_dir: Path | None = None) -> Path:
    """Ensure the persistent data directory, media folder, and secret key exist."""
    target = (
        data_dir
        if data_dir is not None
        else Path(os.environ.get("RENOVAULT_DATA_DIR", str(DEFAULT_DATA_DIR))).expanduser()
    )
    (target / "media").mkdir(parents=True, exist_ok=True)

    secret_file = target / "secret_key"
    if not secret_file.exists():
        secret_file.write_text(secrets.token_hex(50), encoding="utf-8")
        secret_file.chmod(0o600)

    os.environ["RENOVAULT_DATA_DIR"] = str(target)
    os.environ["DJANGO_SECRET_KEY"] = secret_file.read_text(encoding="utf-8").strip()
    return target


def find_free_port(host: str = "127.0.0.1", start_port: int = 8000, max_tries: int = 100) -> int:
    """Find an available TCP port on the given host."""
    for port in range(start_port, start_port + max_tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((host, port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"No free port available in range {start_port}-{start_port + max_tries - 1}")


def wait_for_server(host: str, port: int, timeout: float = 10.0) -> bool:
    """Wait until the local HTTP server accepts TCP connections."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.2):
                return True
        except OSError:
            time.sleep(0.05)
    return False


class MediaFilesHandler:
    """Minimal WSGI middleware to serve user-uploaded media files safely in desktop mode."""

    def __init__(self, application, media_root: Path, media_url: str = "/media/"):
        self.application = application
        self.media_root = media_root.resolve()
        self.media_url = "/" + media_url.lstrip("/")

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO", "")
        if not path.startswith(self.media_url):
            return self.application(environ, start_response)

        rel_path = unquote(path[len(self.media_url) :]).lstrip("/")
        candidate = (self.media_root / rel_path).resolve()

        if (
            not rel_path
            or (candidate != self.media_root and self.media_root not in candidate.parents)
            or not candidate.is_file()
        ):
            start_response("404 Not Found", [("Content-Type", "text/plain; charset=utf-8")])
            return [b"Not Found"]

        content_type, _ = mimetypes.guess_type(str(candidate))
        data = candidate.read_bytes()
        headers = [
            ("Content-Type", content_type or "application/octet-stream"),
            ("Content-Length", str(len(data))),
        ]
        start_response("200 OK", headers)
        return [data]


def build_wsgi_app():
    """Build the WSGI application with static and media file serving."""
    from django.conf import settings
    from django.contrib.staticfiles.handlers import StaticFilesHandler
    from django.core.wsgi import get_wsgi_application

    wsgi_app = StaticFilesHandler(get_wsgi_application())
    return MediaFilesHandler(
        wsgi_app, media_root=Path(settings.MEDIA_ROOT), media_url=settings.MEDIA_URL
    )


def resolve_dock_icon_path() -> Path | None:
    """Return the macOS AppIcon.icns path inside the .app bundle, or the static app icon."""
    bundle = os.environ.get("RENOVAULT_APP_BUNDLE", "").strip()
    if bundle:
        icon = Path(bundle) / "Contents" / "Resources" / "AppIcon.icns"
        if icon.is_file():
            return icon
    fallback = Path(__file__).resolve().parent / "static" / "images" / "app-icon.png"
    return fallback if fallback.is_file() else None


def set_macos_dock_icon(icon_path: Path | None = None) -> None:
    """Set the macOS Dock icon on the shared NSApplication instance."""
    target = icon_path if icon_path is not None else resolve_dock_icon_path()
    if target is None or not target.is_file():
        return

    import AppKit

    app = AppKit.NSApplication.sharedApplication()
    image = AppKit.NSImage.alloc().initWithContentsOfFile_(str(target))
    if image is not None:
        app.setApplicationIconImage_(image)


def request_shutdown() -> None:
    """Close all active pywebview windows to terminate the desktop app cleanly."""
    for window in list(webview.windows):
        window.destroy()


def main() -> None:
    """Initialize Django, start waitress in a background thread, and open pywebview."""
    set_macos_dock_icon()

    import django
    from django.core.management import call_command
    from waitress import serve

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "core.settings")
    ensure_data_dir()

    django.setup()
    call_command("migrate", interactive=False, verbosity=0)

    port = find_free_port()
    wsgi_app = build_wsgi_app()

    server_thread = threading.Thread(
        target=serve,
        args=(wsgi_app,),
        kwargs={"host": "127.0.0.1", "port": port, "threads": 4},
        daemon=True,
    )
    server_thread.start()

    if not wait_for_server("127.0.0.1", port, timeout=15.0):
        raise RuntimeError("Renovault server failed to start within timeout")

    from core.updater import check_for_update

    threading.Thread(target=check_for_update, daemon=True).start()

    webview.settings["ALLOW_DOWNLOADS"] = True
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True

    webview.create_window(
        "Renovault",
        f"http://127.0.0.1:{port}",
        width=1160,
        height=860,
        min_size=(900, 640),
    )
    webview.start(set_macos_dock_icon)


if __name__ == "__main__":
    main()
