"""User & batch academic promotion service."""
from datetime import datetime, timezone
from bson.objectid import ObjectId

try:
    from core.db_access import get_col
    from core.live_state import bump_live_state
    from utils.academic import infer_branch, normalize_semester, normalize_year
    from utils.audit import log_activity
except ImportError:
    from backend.core.db_access import get_col
    from backend.core.live_state import bump_live_state
    from backend.utils.academic import infer_branch, normalize_semester, normalize_year
    from backend.utils.audit import log_activity


def promote_students_batch(data: dict):
    """Promote selected or filtered students by +1 semester or +1 year."""
    users_collection = get_col("users_collection")
    action = (data.get("action") or "next_semester").strip().lower()
    if action not in ("next_semester", "next_year"):
        return None, ("Invalid promotion action. Use next_semester or next_year.", 400)

    target_ids = data.get("user_ids")
    branch_filter = (data.get("branch") or "ALL").strip().lower()
    year_filter = normalize_year(data.get("year"))
    sem_filter = normalize_semester(data.get("semester"))

    query = {"role": {"$regex": "^student$", "$options": "i"}}
    has_explicit_ids = isinstance(target_ids, list) and len(target_ids) > 0
    if has_explicit_ids:
        oids = []
        for raw_id in target_ids:
            try:
                oids.append(ObjectId(str(raw_id)))
            except Exception:
                pass
        if not oids:
            return None, ("No valid student IDs supplied", 400)
        query["_id"] = {"$in": oids}

    students = list(users_collection.find(query))
    updated_count = 0
    skipped_max = 0
    now_utc = datetime.now(timezone.utc)

    for stu in students:
        stu_branch = infer_branch(stu).lower()
        stu_sem = normalize_semester(stu.get("semester"))
        stu_year = normalize_year(stu.get("year"), stu_sem)

        if not has_explicit_ids:
            if branch_filter not in ("", "all", "all branches") and stu_branch != branch_filter:
                continue
            if year_filter and stu_year != year_filter:
                continue
            if sem_filter and stu_sem != sem_filter:
                continue

        cur_sem = int(stu_sem) if stu_sem else 0
        cur_year = int(stu_year) if stu_year else 0

        if action == "next_semester":
            if cur_sem >= 8:
                skipped_max += 1
                continue
            if cur_sem == 0:
                base_sem = ((cur_year - 1) * 2 + 1) if cur_year >= 1 else 1
                new_sem = min(8, base_sem + 1) if cur_year >= 1 else 1
            else:
                new_sem = cur_sem + 1
            new_year = (new_sem - 1) // 2 + 1
        else:
            effective_year = cur_year if cur_year >= 1 else 1
            if effective_year >= 4 and cur_year >= 4:
                skipped_max += 1
                continue
            if cur_year == 0:
                new_year = 1
                new_sem = 1
            else:
                new_year = min(4, effective_year + 1)
                new_sem = min(8, cur_sem + 2) if cur_sem > 0 else (new_year - 1) * 2 + 1

        users_collection.update_one(
            {"_id": stu["_id"]},
            {"$set": {"year": str(new_year), "semester": str(new_sem), "updated_at": now_utc}},
        )
        updated_count += 1

    if updated_count > 0:
        bump_live_state()
        log_activity(
            "student_promote",
            details=f"{action} applied to {updated_count} student(s) (skipped {skipped_max} at max level)",
        )

    return {"success": True, "updated_count": updated_count, "skipped_max": skipped_max}, None
