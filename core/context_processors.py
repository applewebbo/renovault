from django.conf import settings
from django.http import HttpRequest

from core.models import GoogleSyncSettings
from core.sheets_sync import extract_spreadsheet_id


def sync_status(request: HttpRequest) -> dict:
    """Expose Google Sheets auto-sync configuration and pending flag to all templates."""
    cfg = GoogleSyncSettings.get_solo()
    configured = bool(
        cfg.auto_sync
        and extract_spreadsheet_id(cfg.spreadsheet_id)
        and settings.GOOGLE_CREDENTIALS_PATH.exists()
    )
    return {
        "app_version": settings.APP_VERSION,
        "google_sync_configured": configured,
        "google_sync_pending": cfg.pending_sync if configured else False,
    }
