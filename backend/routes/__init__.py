"""Flask Blueprint registry mounting all domain routes cleanly onto the app."""


def register_core_blueprints(app):
    """Register every domain Blueprint (preserving exact URL paths for frontend/API compatibility)."""
    try:
        from routes.auth import auth_bp
        from routes.issues import issues_bp
        from routes.workers import workers_bp
        from routes.admin_users import admin_users_bp
        from routes.announcements import announcements_bp
        from routes.reports import reports_bp
        from routes.system import system_bp
    except ImportError:
        from backend.routes.auth import auth_bp
        from backend.routes.issues import issues_bp
        from backend.routes.workers import workers_bp
        from backend.routes.admin_users import admin_users_bp
        from backend.routes.announcements import announcements_bp
        from backend.routes.reports import reports_bp
        from backend.routes.system import system_bp

    for bp in (
        auth_bp,
        issues_bp,
        workers_bp,
        admin_users_bp,
        announcements_bp,
        reports_bp,
        system_bp,
    ):
        app.register_blueprint(bp)
