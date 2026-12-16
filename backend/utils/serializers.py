"""MongoDB ObjectId, UTC ISO-8601 timestamp, and payload expiry serialization helpers."""
from datetime import datetime, timedelta, timezone


def _to_iso(dt):
    """Normalize datetime or raw string to UTC ISO-8601 string."""
    if dt is None or dt == "":
        return ""
    if hasattr(dt, "isoformat"):
        if getattr(dt, "tzinfo", None) is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return dt.isoformat()
    raw = str(dt).strip()
    if raw and len(raw) >= 19 and "T" in raw and not raw.endswith("Z") and "+" not in raw[10:] and "-" not in raw[10:]:
        return f"{raw}+00:00"
    return raw


def format_document(doc):
    """Convert MongoDB `_id` to string `id` and serialize date fields."""
    if doc and "_id" in doc:
        doc["id"] = str(doc.pop("_id"))
    if doc:
        for field in ("created_at", "updated_at", "expires_at"):
            if doc.get(field) is not None and doc.get(field) != "":
                doc[field] = _to_iso(doc[field])
    return doc


def _extract_month_key(dt, tz_offset_minutes=0):
    """Convert UTC timestamp to YYYY-MM key adjusted for client timezone offset."""
    iso = _to_iso(dt)
    if not iso:
        return ""
    try:
        parsed = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        local_dt = parsed - timedelta(minutes=tz_offset_minutes)
        return local_dt.strftime("%Y-%m")
    except Exception:
        return iso[:7] if len(iso) >= 7 else ""


def _parse_expiry_from_payload(payload):
    """Parse `expires_at` ISO string or `duration_hours` into UTC datetime (or None)."""
    clear_flag = str(payload.get("clear_expiry") or "").lower() in ("true", "1", "yes")
    if clear_flag:
        return None
    duration_raw = payload.get("duration_hours")
    if duration_raw not in (None, "", "none", "null"):
        try:
            hours = float(duration_raw)
            if hours > 0:
                return datetime.now(timezone.utc) + timedelta(hours=hours)
        except (ValueError, TypeError):
            pass
    expires_raw = (payload.get("expires_at") or "").strip()
    if expires_raw:
        try:
            iso_norm = expires_raw.replace("Z", "+00:00")
            dt = datetime.fromisoformat(iso_norm)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except Exception:
            pass
    return None
