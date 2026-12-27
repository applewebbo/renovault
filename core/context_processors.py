from django.conf import settings
from django.http import HttpRequest

from core.models import GoogleSyncSettings
from core.sheets_sync import extract_spreadsheet_id
from core.updater import get_app_bundle_path, get_cached_update_info


def sync_status(request: HttpRequest) -> dict:
    """Expose Google Sheets auto-sync and app update status to all templates."""
    cfg = GoogleSyncSettings.get_solo()
    configured = bool(
        cfg.auto_sync
        and extract_spreadsheet_id(cfg.spreadsheet_id)
        and settings.GOOGLE_CREDENTIALS_PATH.exists()
    )
    update_info = get_cached_update_info()
    return {
        "app_version": settings.APP_VERSION,
        "google_sync_configured": configured,
        "google_sync_pending": cfg.pending_sync if configured else False,
        "update_info": update_info,
        "can_auto_update": get_app_bundle_path() is not None,
    }
