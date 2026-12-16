"""Unified MongoDB collection and monitoring accessor.

Resolves collections through the loaded `app` module first so unit tests
patching `app.<collection>` work transparently across every Blueprint/service,
falling back to `database.db` when imported standalone.
"""
import sys

try:
    from database import db as _db_mod
except ImportError:
    from backend.database import db as _db_mod


def get_col(name: str):
    """Return the active MongoDB collection (honoring test monkeypatches on `app`)."""
    app_mod = sys.modules.get("app") or sys.modules.get("backend.app")
    if app_mod is not None and hasattr(app_mod, name):
        return getattr(app_mod, name)
    return getattr(_db_mod, name, None)


def get_monitor_health():
    """Return optional monitoring.health module if available."""
    app_mod = sys.modules.get("app") or sys.modules.get("backend.app")
    if app_mod is not None and hasattr(app_mod, "monitor_health"):
        return getattr(app_mod, "monitor_health")
    try:
        from monitoring import health as mh
        return mh
    except ImportError:
        try:
            from backend.monitoring import health as mh
            return mh
        except Exception:
            return None
