"""Audit trail logger recording system mutations into MongoDB `activity_logs`."""
from datetime import datetime, timezone
from flask import session

try:
    from core.db_access import get_col
except ImportError:
    from backend.core.db_access import get_col


def log_activity(action, issue=None, details=""):
    """Safely record an audit log entry in MongoDB without breaking main request flow."""
    activity_logs_collection = get_col("activity_logs_collection")
    if activity_logs_collection is None:
        return
    try:
        issue_doc = issue or {}
        entry = {
            "action": action,
            "issue_id": str(issue_doc.get("_id") or issue_doc.get("id") or ""),
            "issue_title": issue_doc.get("title", ""),
            "category": issue_doc.get("category", ""),
            "priority": issue_doc.get("priority", ""),
            "location": issue_doc.get("location", ""),
            "status": issue_doc.get("status", ""),
            "actor_id": session.get("id", ""),
            "actor_user_id": session.get("user_id", ""),
            "actor_name": session.get("name") or session.get("user_id") or "System",
            "actor_role": session.get("role", ""),
            "details": details,
            "created_at": datetime.now(timezone.utc),
        }
        activity_logs_collection.insert_one(entry)
    except Exception:
        pass
