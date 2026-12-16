"""IIE Report & Campus Portal — Modular Flask Application Entrypoint & Facade.

Architecture: Clean Layered Blueprint Architecture
  - core/      : Config, WSGI /api middleware, LiveSync state & DB accessor
  - database/  : MongoDB Atlas connection & indexed collections
  - utils/     : ISO serialization, academic normalization & audit logger
  - services/  : Business logic, batch $in queries & O(N) report aggregations
  - routes/    : Domain-separated Flask Blueprints (auth, issues, workers, etc.)
  - monitoring/: System CPU/RAM/DB health & sanitized ring-buffer logs
  - ai_boss/   : Isolated Admin Boss AI Guardian vault
"""
import os
import sys
from dotenv import load_dotenv
from flask import Flask
from flask_cors import CORS

# Ensure imports resolve cleanly whether executed from repo root or backend/
_BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

load_dotenv()

from core.config import configure_cloudinary, configure_flask_app, get_allowed_origins
from core.live_state import LIVE_STATE, bump_live_state  # noqa: F401 (public facade)
from core.middleware import _ApiPrefixMiddleware, register_request_hooks
from database.db import (  # noqa: F401 (exported for mock/test compatibility)
    users_collection,
    issues_collection,
    pending_users_collection,
    announcements_collection,
    activity_logs_collection,
)
from routes import register_core_blueprints

configure_cloudinary()


def create_app():
    """Application factory wiring middleware, CORS, blueprints, and observability."""
    flask_app = Flask(__name__)
    flask_app.wsgi_app = _ApiPrefixMiddleware(flask_app.wsgi_app)
    configure_flask_app(flask_app)
    CORS(flask_app, supports_credentials=True, origins=get_allowed_origins())
    register_request_hooks(flask_app)

    register_core_blueprints(flask_app)

    global monitor_health
    try:
        from monitoring import health as monitor_health_mod, monitor_bp
        flask_app.register_blueprint(monitor_bp)
        monitor_health = monitor_health_mod
    except Exception as exc:
        monitor_health = None
        print(f"Note on monitoring blueprint: {exc}")

    try:
        from ai_boss import register_ai_boss
        register_ai_boss(flask_app)
    except Exception as exc:
        print(f"Note on ai_boss blueprint: {exc}")

    return flask_app


monitor_health = None
app = create_app()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True, threaded=True)
