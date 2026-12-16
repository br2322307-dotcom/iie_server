"""Authentication & self-registration Blueprint (/auth/me, /login, /logout, /signup)."""
import re
from datetime import datetime, timezone
import pymongo
from flask import Blueprint, jsonify, request, session
from werkzeug.security import check_password_hash, generate_password_hash

try:
    from core.db_access import get_col
    from utils.academic import infer_branch, normalize_semester, normalize_year
except ImportError:
    from backend.core.db_access import get_col
    from backend.utils.academic import infer_branch, normalize_semester, normalize_year

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/auth/me")
def auth_me():
    if "user_id" in session:
        return jsonify({
            "authenticated": True,
            "id": session.get("id"),
            "user_id": session.get("user_id"),
            "name": session.get("name"),
            "role": session.get("role"),
            "branch": session.get("branch", ""),
            "year": session.get("year", ""),
            "semester": session.get("semester", ""),
        })
    return jsonify({"authenticated": False}), 401


@auth_bp.route("/login", methods=["POST"])
def login():
    users_collection = get_col("users_collection")
    if users_collection is None:
        return jsonify({"success": False, "message": "Database connection unavailable."}), 503

    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"success": False, "message": "Invalid request format."}), 400

    user_id_input = str(data.get("user_id") or "").strip()
    password_input = data.get("password")
    if not user_id_input or not isinstance(password_input, str) or not password_input:
        return jsonify({"success": False, "message": "User ID and password are required."}), 400

    try:
        user = users_collection.find_one({
            "$or": [{"student_id": user_id_input}, {"user_id": user_id_input}]
        })
        if not user:
            ci_pattern = f"^{re.escape(user_id_input)}$"
            user = users_collection.find_one({
                "$or": [
                    {"student_id": {"$regex": ci_pattern, "$options": "i"}},
                    {"user_id": {"$regex": ci_pattern, "$options": "i"}},
                ]
            })
    except pymongo.errors.PyMongoError:
        return jsonify({"success": False, "message": "Database query failed. Please try again."}), 503

    pw_hash = user.get("password_hash") if user else None
    password_valid = False
    if isinstance(pw_hash, str) and pw_hash:
        try:
            password_valid = check_password_hash(pw_hash, password_input)
        except (ValueError, TypeError, AttributeError):
            password_valid = False

    if user and password_valid:
        resolved_uid = user.get("student_id") or user.get("user_id") or user_id_input
        resolved_name = user.get("name") or resolved_uid
        resolved_role = (user.get("role") or "student").lower()
        resolved_branch = infer_branch(user)
        resolved_semester = normalize_semester(user.get("semester"))
        resolved_year = normalize_year(user.get("year"), resolved_semester)

        session.permanent = True
        session["id"] = str(user["_id"])
        session["user_id"] = resolved_uid
        session["name"] = resolved_name
        session["role"] = resolved_role
        session["branch"] = resolved_branch
        session["year"] = resolved_year
        session["semester"] = resolved_semester

        return jsonify({
            "success": True,
            "user": {
                "id": str(user["_id"]),
                "user_id": resolved_uid,
                "name": resolved_name,
                "role": resolved_role,
                "branch": resolved_branch,
                "year": resolved_year,
                "semester": resolved_semester,
            },
        })

    return jsonify({"success": False, "message": "Invalid ID or Password! Please try again."}), 401


@auth_bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"success": True})


@auth_bp.route("/signup", methods=["POST"])
def signup():
    users_collection = get_col("users_collection")
    pending_users_collection = get_col("pending_users_collection")

    data = request.get_json(silent=True)
    if not data:
        return jsonify({"success": False, "message": "Invalid request format"}), 400

    client_id = data.get("client_id", "").strip()
    role = data.get("role", "student").strip().lower()
    branch = (data.get("branch") or "").strip()
    raw_semester = normalize_semester(data.get("semester"))
    raw_year = normalize_year(data.get("year"), raw_semester)
    if role == "student":
        if not raw_year:
            raw_year = "1"
        if not raw_semester:
            raw_semester = str((int(raw_year) - 1) * 2 + 1)

    first_name = data.get("first_name", "").strip()
    last_name = data.get("last_name", "").strip()
    email = data.get("email", "").strip()
    mobile = data.get("mobile", "").strip()
    password = data.get("password", "").strip()

    if not all([client_id, first_name, email, mobile, password]):
        return jsonify({"success": False, "message": "All required fields must be filled."}), 400

    if role not in ["student", "faculty"]:
        return jsonify({"success": False, "message": "Invalid role."}), 400

    existing_user = users_collection.find_one({
        "$or": [{"student_id": client_id}, {"user_id": client_id}, {"email": email}]
    })
    if existing_user:
        return jsonify({"success": False, "message": "Account with this ID or Email already exists."}), 400

    existing_pending = pending_users_collection.find_one({
        "$or": [{"client_id": client_id}, {"email": email}]
    })
    if existing_pending:
        return jsonify({"success": False, "message": "Registration already submitted and waiting for Admin approval."}), 400

    pending_user = {
        "client_id": client_id,
        "first_name": first_name,
        "last_name": last_name,
        "email": email,
        "mobile": mobile,
        "role": role,
        "branch": branch or infer_branch({"student_id": client_id}),
        "year": raw_year if role == "student" else "",
        "semester": raw_semester if role == "student" else "",
        "password_hash": generate_password_hash(password),
        "created_at": datetime.now(timezone.utc),
    }
    pending_users_collection.insert_one(pending_user)
    return jsonify({"success": True, "message": "Registration submitted! Please wait for Admin approval."})
