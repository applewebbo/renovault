import os
import sys
import threading

from django.apps import AppConfig


class CoreConfig(AppConfig):
    """Application config that flushes pending Google Sheets sync on server startup."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "core"

    def ready(self) -> None:  # pragma: no cover - startup hook
        if "runserver" in sys.argv and (
            "--noreload" in sys.argv or os.environ.get("RUN_MAIN") == "true"
        ):
            from core.sheets_sync import flush_pending_sync

            threading.Timer(1.5, flush_pending_sync).start()
