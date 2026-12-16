"""Centralized environment, Cloudinary, session cookie, and CORS configuration."""
import os
from datetime import timedelta
import cloudinary


def configure_cloudinary():
    """Initialize Cloudinary SDK using environment credentials."""
    cloudinary.config(
        cloud_name=os.getenv("CLOUDINARY_CLOUD_NAME"),
        api_key=os.getenv("CLOUDINARY_API_KEY"),
        api_secret=os.getenv("CLOUDINARY_API_SECRET"),
        secure=True,
    )


def configure_flask_app(app):
    """Apply secret key, session lifetime, and Vercel-aware cookie policy."""
    is_vercel = os.getenv("VERCEL") == "1"
    app.secret_key = os.getenv("SECRET_KEY") or "iie_portal_persistent_secret_key_2026"
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=7)

    if is_vercel:
        app.config.update(
            SESSION_COOKIE_SECURE=True,
            SESSION_COOKIE_SAMESITE="None",
            SESSION_COOKIE_HTTPONLY=True,
        )
    else:
        app.config.update(
            SESSION_COOKIE_SECURE=False,
            SESSION_COOKIE_SAMESITE="Lax",
            SESSION_COOKIE_HTTPONLY=True,
        )


def get_allowed_origins():
    """Build CORS origin allowlist for localhost dev and Vercel deployments."""
    origins = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        r"^https:\/\/.*\.vercel\.app$",
    ]
    custom_frontend = os.getenv("FRONTEND_URL")
    if custom_frontend:
        origins.append(custom_frontend.rstrip("/"))
    return origins
