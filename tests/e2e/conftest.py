import threading

import pytest
from django.core.signals import request_finished
from django.db import connections


@pytest.fixture(scope="session")
def base_url():
    """Override pytest-playwright's class-based fallback fixture to avoid PytestRemovedIn10Warning."""
    return None


@pytest.fixture(autouse=True, scope="session")
def _close_live_server_worker_db_connections():
    """Close worker-thread SQLite connections after each live_server request to avoid ResourceWarning."""
    main_thread = threading.main_thread()

    def _close_worker_connections(**_kwargs):
        if threading.current_thread() is main_thread:
            return
        for conn in connections.all(initialized_only=True):
            if conn.connection is not None:
                conn.connection.close()
                conn.connection = None

    request_finished.connect(_close_worker_connections)
    try:
        yield
    finally:
        request_finished.disconnect(_close_worker_connections)
