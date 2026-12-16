"""Monthly audit report aggregation service using single-pass O(N) counting."""
from datetime import datetime, timedelta, timezone

try:
    from core.db_access import get_col
    from utils.serializers import _to_iso, format_document, _extract_month_key
except ImportError:
    from backend.core.db_access import get_col
    from backend.utils.serializers import _to_iso, format_document, _extract_month_key


def generate_monthly_report_data(requested_month: str, tz_offset: int):
    """Build monthly summary, deleted report records, and activity audit logs."""
    tz_offset = max(-840, min(840, tz_offset))
    local_now = datetime.now(timezone.utc) - timedelta(minutes=tz_offset)
    current_month = local_now.strftime("%Y-%m")
    selected_month = requested_month if requested_month else current_month

    issues_collection = get_col("issues_collection")
    activity_logs_collection = get_col("activity_logs_collection")
    users_collection = get_col("users_collection")

    all_issues = list(issues_collection.find().sort("_id", -1)) if issues_collection is not None else []
    all_logs = list(activity_logs_collection.find().sort("_id", -1)) if activity_logs_collection is not None else []

    user_map = {}
    if users_collection is not None:
        for u in users_collection.find({}, {"password_hash": 0}):
            user_map[str(u["_id"])] = {
                "name": u.get("name") or u.get("student_id") or u.get("user_id") or "Unknown",
                "student_id": u.get("student_id") or u.get("user_id") or "Unknown",
                "role": u.get("role", "student"),
            }

    available_months_set = {current_month}
    formatted_issues = []
    pending_count = in_progress_count = review_count = resolved_count = rejected_count = 0
    category_breakdown = {}

    for raw in all_issues:
        doc = format_document(dict(raw))
        created_iso = _to_iso(doc.get("created_at"))
        doc["created_at"] = created_iso
        month_key = _extract_month_key(created_iso, tz_offset)
        if month_key:
            available_months_set.add(month_key)

        owner_info = user_map.get(str(doc.get("owner_id", "")), {})
        doc["reporter_name"] = owner_info.get("name", "Unknown")
        doc["student_id"] = owner_info.get("student_id", "Unknown")
        doc["reporter_role"] = owner_info.get("role", "student")

        if selected_month == "all" or month_key == selected_month:
            formatted_issues.append(doc)
            st = doc.get("status") or "Pending"
            if st == "Pending":
                pending_count += 1
            elif st in ("Assigned", "In Progress", "Worker Done"):
                in_progress_count += 1
            elif st == "Review Pending":
                review_count += 1
            elif st == "Resolved":
                resolved_count += 1
            elif st == "Rejected":
                rejected_count += 1
            cat = (doc.get("category") or "other").lower()
            category_breakdown[cat] = category_breakdown.get(cat, 0) + 1

    formatted_logs = []
    deleted_issues = []
    for raw_log in all_logs:
        log_doc = format_document(dict(raw_log))
        created_iso = _to_iso(log_doc.get("created_at"))
        log_doc["created_at"] = created_iso
        month_key = _extract_month_key(created_iso, tz_offset)
        if month_key:
            available_months_set.add(month_key)

        if selected_month == "all" or month_key == selected_month:
            formatted_logs.append(log_doc)
            if log_doc.get("action") == "issue_deleted":
                deleted_issues.append(log_doc)

    total_issues = len(formatted_issues)
    resolution_rate = round((resolved_count / total_issues) * 100) if total_issues else 0

    return {
        "month": selected_month,
        "available_months": sorted(available_months_set, reverse=True),
        "summary": {
            "total_issues": total_issues,
            "pending": pending_count,
            "in_progress": in_progress_count,
            "review_pending": review_count,
            "resolved": resolved_count,
            "rejected": rejected_count,
            "deleted_count": len(deleted_issues),
            "total_activities": len(formatted_logs),
            "resolution_rate": resolution_rate,
        },
        "category_breakdown": category_breakdown,
        "issues": formatted_issues,
        "deleted_issues": deleted_issues,
        "activity_logs": formatted_logs,
    }
