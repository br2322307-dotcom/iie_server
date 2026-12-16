"""LiveSync pulse, cache management, system reset, and health Blueprint."""
import time
from datetime import datetime, timezone
import pymongo
from flask import Blueprint, g, jsonify, render_template, request, session

try:
    from core.db_access import get_col, get_monitor_health
    from core.live_state import LIVE_STATE, _PULSE_DB_SNAPSHOT, bump_live_state, reset_live_state
except ImportError:
    from backend.core.db_access import get_col, get_monitor_health
    from backend.core.live_state import LIVE_STATE, _PULSE_DB_SNAPSHOT, bump_live_state, reset_live_state

system_bp = Blueprint("system", __name__)


@system_bp.route("/live/pulse", methods=["GET"])
def live_pulse():
    """Fast O(1) live-version signature so connected clients stay synced with zero manual reload."""
    now_mono = time.monotonic()
    if now_mono - _PULSE_DB_SNAPSHOT["ts"] >= 15.0:
        issues_collection = get_col("issues_collection")
        announcements_collection = get_col("announcements_collection")
        activity_logs_collection = get_col("activity_logs_collection")
        issues_cnt = ann_cnt = logs_cnt = 0
        try:
            if issues_collection is not None:
                issues_cnt = issues_collection.estimated_document_count()
            if announcements_collection is not None:
                ann_cnt = announcements_collection.estimated_document_count()
            if activity_logs_collection is not None:
                logs_cnt = activity_logs_collection.estimated_document_count()
        except Exception:
            pass
        _PULSE_DB_SNAPSHOT["sig"] = f"{issues_cnt}|{ann_cnt}|{logs_cnt}"
        _PULSE_DB_SNAPSHOT["ts"] = now_mono

    signature = f"{LIVE_STATE['seq']}|{_PULSE_DB_SNAPSHOT['sig']}"
    return jsonify({
        "ok": True,
        "signature": signature,
        "seq": LIVE_STATE["seq"],
        "updated_at": LIVE_STATE["updated_at"],
        "last_cache_reload": LIVE_STATE["last_cache_reload"],
        "server_time": datetime.now(timezone.utc).isoformat(),
    }), 200


@system_bp.route("/admin/cache_report", methods=["GET"])
def admin_cache_report():
    if "user_id" not in session or session.get("role") != "admin":
        return jsonify({"error": "Unauthorized"}), 401

    monitor_health = get_monitor_health()
    stats = monitor_health.api_statistics() if monitor_health else {}
    return jsonify({
        "ok": True,
        "live_seq": LIVE_STATE["seq"],
        "updated_at": LIVE_STATE["updated_at"],
        "last_cache_reload": LIVE_STATE["last_cache_reload"],
        "api_cache_policy": "no-store, no-cache, must-revalidate, max-age=0",
        "static_asset_policy": "immutable hashed chunks + no-cache HTML shell",
        "api_stats": stats,
        "server_time": datetime.now(timezone.utc).isoformat(),
    }), 200


@system_bp.route("/admin/cache_reload", methods=["POST"])
def admin_cache_reload():
    if "user_id" not in session or session.get("role") != "admin":
        return jsonify({"error": "Unauthorized"}), 401

    now_iso = datetime.now(timezone.utc).isoformat()
    LIVE_STATE["last_cache_reload"] = now_iso
    bump_live_state()
    return jsonify({
        "ok": True,
        "live_seq": LIVE_STATE["seq"],
        "last_cache_reload": now_iso,
    }), 200


@system_bp.route("/admin/system_reset", methods=["POST"])
def admin_system_reset():
    """Admin-only wipe of project data, audit logs, pending users, and LiveSync memory."""
    if "user_id" not in session or (session.get("role") or "").lower() != "admin":
        return jsonify({"error": "Unauthorized — Admin access required"}), 401

    payload = request.get_json(silent=True) or {}
    include_users = bool(payload.get("include_users", False))

    cleared = {
        "issues": 0,
        "announcements": 0,
        "activity_logs": 0,
        "pending_users": 0,
        "users": 0,
    }

    issues_collection = get_col("issues_collection")
    announcements_collection = get_col("announcements_collection")
    activity_logs_collection = get_col("activity_logs_collection")
    pending_users_collection = get_col("pending_users_collection")
    users_collection = get_col("users_collection")

    try:
        if issues_collection is not None:
            cleared["issues"] = issues_collection.delete_many({}).deleted_count
        if announcements_collection is not None:
            cleared["announcements"] = announcements_collection.delete_many({}).deleted_count
        if activity_logs_collection is not None:
            cleared["activity_logs"] = activity_logs_collection.delete_many({}).deleted_count
        if pending_users_collection is not None:
            cleared["pending_users"] = pending_users_collection.delete_many({}).deleted_count
        if include_users and users_collection is not None:
            cleared["users"] = users_collection.delete_many({
                "role": {"$not": {"$regex": "^admin$", "$options": "i"}}
            }).deleted_count
    except pymongo.errors.PyMongoError as exc:
        return jsonify({"success": False, "error": f"Database reset failed: {exc}"}), 500

    now_iso = reset_live_state()

    monitor_health = get_monitor_health()
    if monitor_health is not None:
        try:
            for attr in ("API_COUNTERS", "API_LATENCIES", "_requests", "requests", "latency_samples", "errors"):
                container = getattr(monitor_health, attr, None)
                if isinstance(container, (list, dict, set)):
                    container.clear()
        except Exception:
            pass

    g.skip_live_bump = True
    g.skip_metrics_update = True

    return jsonify({
        "success": True,
        "cleared": cleared,
        "include_users": include_users,
        "live_seq": LIVE_STATE["seq"],
        "reset_at": now_iso,
    }), 200


@system_bp.route("/health", methods=["GET"])
def health():
    return {"status": "success", "message": "Backend is running!"}, 200


@system_bp.route("/favicon.ico", methods=["GET"])
@system_bp.route("/favicon.png", methods=["GET"])
def favicon():
    return "", 204


@system_bp.route("/")
def web():
    return render_template("index.html")
