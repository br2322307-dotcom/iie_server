"""Targeted announcements & auto-expiry Blueprint (/announcements, /announcements/<id>)."""
from datetime import datetime, timezone
from bson.objectid import ObjectId
import cloudinary.uploader
from flask import Blueprint, jsonify, request, session

try:
    from core.db_access import get_col
    from core.live_state import bump_live_state
    from utils.academic import infer_branch, normalize_semester, normalize_year
    from utils.serializers import _to_iso, _parse_expiry_from_payload
except ImportError:
    from backend.core.db_access import get_col
    from backend.core.live_state import bump_live_state
    from backend.utils.academic import infer_branch, normalize_semester, normalize_year
    from backend.utils.serializers import _to_iso, _parse_expiry_from_payload

announcements_bp = Blueprint("announcements", __name__)


def _list_announcements():
    announcements_collection = get_col("announcements_collection")
    users_collection = get_col("users_collection")

    now = datetime.now(timezone.utc)
    current_role = (session.get("role") or "").lower()
    current_uid = (session.get("user_id") or "").strip().lower()
    current_branch = (session.get("branch") or infer_branch({"student_id": session.get("user_id")})).strip().lower()
    current_year = normalize_year(session.get("year"), session.get("semester"))
    current_semester = normalize_semester(session.get("semester"))
    fresh_profile_checked = False
    worker_dept = current_branch
    is_admin = current_role == "admin"

    def _refresh_profile_once():
        nonlocal fresh_profile_checked, worker_dept, current_semester, current_year, current_branch
        if fresh_profile_checked or users_collection is None:
            return
        fresh_profile_checked = True
        try:
            u_doc = users_collection.find_one({
                "$or": [{"student_id": session.get("user_id")}, {"user_id": session.get("user_id")}]
            })
            if u_doc:
                worker_dept = (u_doc.get("category") or u_doc.get("department") or infer_branch(u_doc) or worker_dept).strip().lower()
                current_semester = normalize_semester(u_doc.get("semester")) or current_semester
                current_year = normalize_year(u_doc.get("year"), current_semester) or current_year
                current_branch = (infer_branch(u_doc) or current_branch).strip().lower()
        except Exception:
            pass

    raw_list = list(announcements_collection.find().sort("created_at", -1))
    visible = []
    for a in raw_list:
        doc = dict(a)
        doc["_id"] = str(doc["_id"])
        doc["id"] = doc["_id"]
        if "created_at" in doc and doc["created_at"] is not None:
            doc["created_at"] = _to_iso(doc["created_at"])

        expires_raw = doc.get("expires_at")
        is_expired = False
        if expires_raw:
            try:
                if hasattr(expires_raw, "tzinfo"):
                    exp_dt = expires_raw if expires_raw.tzinfo else expires_raw.replace(tzinfo=timezone.utc)
                else:
                    exp_dt = datetime.fromisoformat(str(expires_raw).replace("Z", "+00:00"))
                    if exp_dt.tzinfo is None:
                        exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                is_expired = now >= exp_dt
                doc["expires_at"] = exp_dt.isoformat()
            except Exception:
                doc["expires_at"] = str(expires_raw)

        doc["is_expired"] = is_expired
        doc.setdefault("category", "General")
        doc.setdefault("target_role", "all")
        doc.setdefault("target_branch", "All")
        doc.setdefault("target_year", "All")
        doc.setdefault("target_semester", "All")
        doc.setdefault("target_student_id", "")
        doc.setdefault("target_student_name", "")

        if is_admin:
            visible.append(doc)
            continue
        if is_expired:
            continue

        t_student = (doc.get("target_student_id") or "").strip().lower()
        t_role = (doc.get("target_role") or "all").strip().lower()
        t_branch = (doc.get("target_branch") or "all").strip().lower()
        t_year = normalize_year(doc.get("target_year"))
        t_semester = normalize_semester(doc.get("target_semester"))

        if t_student:
            if current_uid and t_student == current_uid:
                visible.append(doc)
            continue

        if current_role and t_role != "all" and t_role != current_role:
            continue

        if current_uid and t_branch not in ("", "all", "all branches", "all departments"):
            _refresh_profile_once()
            if current_role == "worker":
                if worker_dept != t_branch:
                    continue
            elif current_branch != t_branch:
                continue

        if (t_year or t_semester) and current_uid:
            if current_role != "student":
                continue
            _refresh_profile_once()
            if t_year and current_year != t_year:
                continue
            if t_semester and current_semester != t_semester:
                continue

        visible.append(doc)

    return jsonify({"announcements": visible})


@announcements_bp.route("/announcements", methods=["GET", "POST"])
def handle_announcements():
    if request.method == "GET":
        return _list_announcements()

    if "user_id" not in session or session.get("role") != "admin":
        return jsonify({"error": "Unauthorized"}), 401

    announcements_collection = get_col("announcements_collection")
    payload = request.form if request.form else (request.get_json(silent=True) or {})
    title = (payload.get("title") or "").strip()
    message = (payload.get("message") or "").strip()
    if not title or not message:
        return jsonify({"error": "Title and message are required."}), 400

    image_url = ""
    if "image" in request.files:
        file = request.files["image"]
        if file.filename != "":
            try:
                upload_result = cloudinary.uploader.upload(file, folder="iie_announcements")
                image_url = upload_result.get("secure_url", "")
            except Exception as e:
                print(f"Cloudinary upload error: {e}")

    announcement = {
        "title": title,
        "message": message,
        "category": (payload.get("category") or "General").strip() or "General",
        "target_role": (payload.get("target_role") or "all").strip().lower() or "all",
        "target_branch": (payload.get("target_branch") or "All").strip() or "All",
        "target_year": normalize_year(payload.get("target_year")) or "All",
        "target_semester": normalize_semester(payload.get("target_semester")) or "All",
        "target_student_id": (payload.get("target_student_id") or "").strip(),
        "target_student_name": (payload.get("target_student_name") or "").strip(),
        "expires_at": _parse_expiry_from_payload(payload),
        "image_url": image_url,
        "created_at": datetime.now(timezone.utc),
    }
    announcements_collection.insert_one(announcement)
    bump_live_state()
    announcement["_id"] = str(announcement["_id"])
    announcement["id"] = announcement["_id"]
    announcement["created_at"] = announcement["created_at"].isoformat()
    if announcement["expires_at"]:
        announcement["expires_at"] = announcement["expires_at"].isoformat()
    return jsonify({"success": True, "announcement": announcement}), 201


@announcements_bp.route("/announcements/<string:ann_id>", methods=["PUT", "DELETE"])
def manage_announcement(ann_id):
    if "user_id" not in session or session.get("role") != "admin":
        return jsonify({"error": "Unauthorized"}), 401

    announcements_collection = get_col("announcements_collection")
    try:
        oid = ObjectId(ann_id)
    except Exception:
        return jsonify({"error": "Invalid announcement ID"}), 400

    if request.method == "DELETE":
        res = announcements_collection.delete_one({"_id": oid})
        if res.deleted_count == 0:
            return jsonify({"error": "Announcement not found"}), 404
        bump_live_state()
        return jsonify({"success": True})

    existing = announcements_collection.find_one({"_id": oid})
    if not existing:
        return jsonify({"error": "Announcement not found"}), 404

    payload = request.form if request.form else (request.get_json(silent=True) or {})
    update_fields = {"updated_at": datetime.now(timezone.utc)}

    if "title" in payload:
        title = (payload.get("title") or "").strip()
        if not title:
            return jsonify({"error": "Title cannot be empty"}), 400
        update_fields["title"] = title

    if "message" in payload:
        message = (payload.get("message") or "").strip()
        if not message:
            return jsonify({"error": "Message cannot be empty"}), 400
        update_fields["message"] = message

    for key in (
        "category", "target_role", "target_branch", "target_year",
        "target_semester", "target_student_id", "target_student_name",
    ):
        if key in payload:
            val = (payload.get(key) or "").strip()
            if key == "target_role":
                val = (val or "all").lower()
            elif key == "target_branch":
                val = val or "All"
            elif key == "target_year":
                val = normalize_year(val) or "All"
            elif key == "target_semester":
                val = normalize_semester(val) or "All"
            elif key == "category":
                val = val or "General"
            update_fields[key] = val

    if "clear_expiry" in payload or "duration_hours" in payload or "expires_at" in payload:
        update_fields["expires_at"] = _parse_expiry_from_payload(payload)

    if "image" in request.files:
        file = request.files["image"]
        if file.filename != "":
            try:
                upload_result = cloudinary.uploader.upload(file, folder="iie_announcements")
                if upload_result.get("secure_url"):
                    update_fields["image_url"] = upload_result["secure_url"]
            except Exception as e:
                print(f"Cloudinary upload error: {e}")

    announcements_collection.update_one({"_id": oid}, {"$set": update_fields})
    bump_live_state()
    return jsonify({"success": True})
