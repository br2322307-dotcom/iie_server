"""Admin dashboard, user/worker/pending account management, and batch promotion Blueprint."""
from datetime import datetime, timezone
from bson.objectid import ObjectId
from flask import Blueprint, jsonify, request, session
from werkzeug.security import generate_password_hash

try:
    from core.db_access import get_col
    from core.live_state import bump_live_state
    from services.issue_service import fetch_admin_issues_with_reporters
    from services.user_service import promote_students_batch
    from utils.academic import infer_branch, normalize_semester, normalize_year
    from utils.serializers import _to_iso
except ImportError:
    from backend.core.db_access import get_col
    from backend.core.live_state import bump_live_state
    from backend.services.issue_service import fetch_admin_issues_with_reporters
    from backend.services.user_service import promote_students_batch
    from backend.utils.academic import infer_branch, normalize_semester, normalize_year
    from backend.utils.serializers import _to_iso

admin_users_bp = Blueprint("admin_users", __name__)


def _require_admin():
    if "user_id" not in session or session.get("role") != "admin":
        return jsonify({"error": "Unauthorized"}), 401
    return None


@admin_users_bp.route("/admin/dashboard")
def admin_dashboard():
    err = _require_admin()
    if err:
        return err
    return jsonify({"issues": fetch_admin_issues_with_reporters()})


@admin_users_bp.route("/admin/users", methods=["GET"])
def get_all_users():
    err = _require_admin()
    if err:
        return err

    users_collection = get_col("users_collection")
    users = list(users_collection.find({}, {"password_hash": 0}))
    for u in users:
        u["_id"] = str(u["_id"])
        u["id"] = u["_id"]
        u["branch"] = infer_branch(u)
        dept = (u.get("category") or u.get("department") or "").strip()
        u["category"] = dept
        u["department"] = dept
        sem = normalize_semester(u.get("semester"))
        yr = normalize_year(u.get("year"), sem)
        u["semester"] = sem
        u["year"] = yr
    return jsonify({"users": users})


@admin_users_bp.route("/admin/users/<string:user_id>", methods=["PUT", "DELETE"])
def manage_user_record(user_id):
    err = _require_admin()
    if err:
        return err

    users_collection = get_col("users_collection")
    try:
        oid = ObjectId(user_id)
    except Exception:
        return jsonify({"error": "Invalid user ID"}), 400

    if request.method == "DELETE":
        users_collection.delete_one({"_id": oid})
        bump_live_state()
        return jsonify({"success": True})

    data = request.get_json(silent=True) or {}
    updates = {}
    if "name" in data and (data.get("name") or "").strip():
        updates["name"] = data.get("name").strip()
    if "branch" in data:
        updates["branch"] = (data.get("branch") or "").strip()

    if "semester" in data or "year" in data:
        sem = normalize_semester(data.get("semester"))
        yr = normalize_year(data.get("year"), sem)
        if "semester" in data:
            updates["semester"] = sem
        if "year" in data or sem:
            updates["year"] = yr

    if not updates:
        return jsonify({"error": "No valid fields to update"}), 400

    updates["updated_at"] = datetime.now(timezone.utc)
    res = users_collection.update_one({"_id": oid}, {"$set": updates})
    if res.matched_count == 0:
        return jsonify({"error": "User not found"}), 404
    bump_live_state()
    return jsonify({"success": True, "updates": updates})


@admin_users_bp.route("/admin/students/promote", methods=["POST"])
def promote_students():
    err = _require_admin()
    if err:
        return err

    payload = request.get_json(silent=True) or {}
    result, error_tuple = promote_students_batch(payload)
    if error_tuple:
        msg, code = error_tuple
        return jsonify({"error": msg}), code
    return jsonify(result)


@admin_users_bp.route("/admin/add_worker", methods=["POST"])
def add_worker():
    err = _require_admin()
    if err:
        return err

    users_collection = get_col("users_collection")
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    user_id = (data.get("user_id") or "").strip()
    password = data.get("password") or ""
    category = (data.get("category") or data.get("department") or "General").strip()

    if not name or not user_id or not password:
        return jsonify({"error": "Name, user ID, and password are required"}), 400
    if users_collection.find_one({"user_id": user_id}):
        return jsonify({"error": "User ID already exists"}), 400

    worker = {
        "name": name,
        "user_id": user_id,
        "student_id": user_id,
        "password_hash": generate_password_hash(password),
        "role": "worker",
        "category": category,
        "created_at": datetime.now(timezone.utc),
    }
    users_collection.insert_one(worker)
    return jsonify({"success": True})


@admin_users_bp.route("/admin/add_user", methods=["POST"])
def add_user():
    err = _require_admin()
    if err:
        return err

    users_collection = get_col("users_collection")
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    user_id = (data.get("user_id") or "").strip()
    password = data.get("password") or ""
    role = (data.get("role") or "student").strip().lower()
    branch = (data.get("branch") or "").strip()
    semester = normalize_semester(data.get("semester"))
    year = normalize_year(data.get("year"), semester)
    if role == "student":
        if not year:
            year = "1"
        if not semester:
            semester = str((int(year) - 1) * 2 + 1)

    if not name or not user_id or not password:
        return jsonify({"error": "Name, user ID, and password are required"}), 400
    if users_collection.find_one({"user_id": user_id}):
        return jsonify({"error": "User ID already exists"}), 400

    new_user = {
        "name": name,
        "user_id": user_id,
        "student_id": user_id,
        "password_hash": generate_password_hash(password),
        "role": role,
        "branch": branch or infer_branch({"student_id": user_id}),
        "year": year if role == "student" else "",
        "semester": semester if role == "student" else "",
        "created_at": datetime.now(timezone.utc),
    }
    users_collection.insert_one(new_user)
    bump_live_state()
    return jsonify({"success": True})


@admin_users_bp.route("/admin/pending_users", methods=["GET"])
def get_pending_users():
    err = _require_admin()
    if err:
        return err

    pending_users_collection = get_col("pending_users_collection")
    pending_users = list(pending_users_collection.find().sort("created_at", -1))
    formatted = []
    for u in pending_users:
        sem = normalize_semester(u.get("semester"))
        yr = normalize_year(u.get("year"), sem)
        formatted.append({
            "id": str(u["_id"]),
            "_id": str(u["_id"]),
            "client_id": u.get("client_id"),
            "first_name": u.get("first_name"),
            "last_name": u.get("last_name"),
            "email": u.get("email"),
            "mobile": u.get("mobile"),
            "role": u.get("role", "student"),
            "branch": u.get("branch") or infer_branch({"student_id": u.get("client_id")}),
            "year": yr,
            "semester": sem,
            "created_at": _to_iso(u.get("created_at")),
        })
    return jsonify({"pending_users": formatted})


@admin_users_bp.route("/admin/approve_user/<string:user_id>", methods=["POST"])
def approve_user(user_id):
    err = _require_admin()
    if err:
        return err

    pending_users_collection = get_col("pending_users_collection")
    users_collection = get_col("users_collection")

    data = request.get_json(silent=True) or {}
    action = data.get("action")

    try:
        pending_user = pending_users_collection.find_one({"_id": ObjectId(user_id)})
    except Exception:
        return jsonify({"error": "Invalid user ID"}), 400

    if not pending_user:
        return jsonify({"error": "User not found in pending list"}), 404

    if action == "approve":
        full_name = f"{pending_user.get('first_name', '')} {pending_user.get('last_name', '')}".strip()
        client_id = pending_user.get("client_id")
        role_val = (pending_user.get("role") or "student").lower()
        sem = normalize_semester(pending_user.get("semester"))
        yr = normalize_year(pending_user.get("year"), sem)
        new_user = {
            "name": full_name or client_id,
            "student_id": client_id,
            "user_id": client_id,
            "role": role_val,
            "branch": pending_user.get("branch") or infer_branch({"student_id": client_id}),
            "year": yr if role_val == "student" else "",
            "semester": sem if role_val == "student" else "",
            "email": pending_user.get("email"),
            "mobile": pending_user.get("mobile"),
            "password_hash": pending_user.get("password_hash"),
            "created_at": datetime.now(timezone.utc),
        }
        users_collection.insert_one(new_user)
        bump_live_state()

    pending_users_collection.delete_one({"_id": ObjectId(user_id)})
    return jsonify({"success": True})
