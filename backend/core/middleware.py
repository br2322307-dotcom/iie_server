"""WSGI /api prefix normalization and Flask request lifecycle instrumentation."""
import time
from flask import g, request
try:
    from core.live_state import bump_live_state
    from core.db_access import get_monitor_health
except ImportError:
    from backend.core.live_state import bump_live_state
    from backend.core.db_access import get_monitor_health


class _ApiPrefixMiddleware:
    """Allow both /api/<route> and /<route> requests to match Flask routes consistently."""

    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO", "")
        if path == "/api":
            environ["PATH_INFO"] = "/"
        elif path.startswith("/api/"):
            environ["PATH_INFO"] = path[4:]
        return self.wsgi_app(environ, start_response)


def register_request_hooks(app):
    """Attach timing, cache-control, auto-LiveSync bump, and telemetry hooks."""

    @app.before_request
    def _track_start():
        g.start_time = time.perf_counter()

    @app.after_request
    def _track_end(response):
        if response.mimetype == "application/json":
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"

        if request.method in ("POST", "PUT", "DELETE", "PATCH") and response.status_code < 400:
            if not getattr(g, "skip_live_bump", False):
                bump_live_state()

        monitor_health = get_monitor_health()
        if monitor_health and hasattr(g, "start_time") and not getattr(g, "skip_metrics_update", False):
            try:
                elapsed = (time.perf_counter() - g.start_time) * 1000
                monitor_health.API_COUNTERS.setdefault("total", 0)
                monitor_health.API_COUNTERS["total"] += 1
                if response.status_code < 400:
                    monitor_health.API_COUNTERS.setdefault("success", 0)
                    monitor_health.API_COUNTERS["success"] += 1
                else:
                    monitor_health.API_COUNTERS.setdefault("fail", 0)
                    monitor_health.API_COUNTERS["fail"] += 1
                ep = request.path
                monitor_health.API_COUNTERS.setdefault("endpoints", {})
                monitor_health.API_COUNTERS["endpoints"].setdefault(ep, 0)
                monitor_health.API_COUNTERS["endpoints"][ep] += 1
                prev = monitor_health.API_LATENCIES.get("avg", 0)
                count = monitor_health.API_LATENCIES.get("count", 0) + 1
                monitor_health.API_LATENCIES["avg"] = (prev * (count - 1) + elapsed) / count
                monitor_health.API_LATENCIES["count"] = count
            except Exception:
                pass
        return response
