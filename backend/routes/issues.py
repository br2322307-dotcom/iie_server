"""Student, Faculty & Admin Issue lifecycle Blueprint."""
from datetime import datetime, timezone
from bson.objectid import ObjectId
import cloudinary.uploader
import pymongo
from flask import Blueprint, jsonify, request, session

try:
    from core.db_access import get_col
    from services.issue_service import fetch_student_dashboard_issues
    from utils.audit import log_activity
    from utils.serializers import _to_iso
except ImportError:
    from backend.core.db_access import get_col
    from backend.services.issue_service import fetch_student_dashboard_issues
    from backend.utils.audit import log_activity
    from backend.utils.serializers import _to_iso

issues_bp = Blueprint("issues", __name__)


@issues_bp.route("/student/dashboard")
def student_dashboard():
    if "user_id" not in session or session.get("role", "").lower() not in ["student", "faculty"]:
        return jsonify({"error": "Unauthorized"}), 401

    all_issues, my_issues = fetch_student_dashboard_issues(session["id"])
    return jsonify({"all_issues": all_issues, "my_issues": my_issues})


@issues_bp.route("/issues", methods=["POST"])
def submit_issue():
    role = session.get("role", "").lower()
    if "user_id" not in session or role not in ["student", "faculty"]:
        return jsonify({"error": "Unauthorized: Only students and faculty can submit issues."}), 401

    issues_collection = get_col("issues_collection")
    try:
        if request.content_type and "multipart/form-data" in request.content_type:
            data = request.form
        else:
            data = request.get_json(silent=True)

        if not data and not request.files:
            return jsonify({"error": "Invalid request format"}), 400
        if not isinstance(data, dict) and not hasattr(data, "get"):
            return jsonify({"error": "Invalid request format, expected JSON object"}), 400

        title = data.get("title")
        category = data.get("category")
        priority = data.get("priority")
        description = data.get("description")
        location = data.get("location")

        if title is None or category is None or description is None or location is None:
            return jsonify({"error": "Missing required fields or invalid types."}), 400
        if not all(isinstance(v, str) for v in (title, category, description, location)):
            return jsonify({"error": "Missing required fields or invalid types."}), 400

        title, category, description, location = (
            title.strip(),
            category.strip(),
            description.strip(),
            location.strip(),
        )
        if not all([title, category, description, location]):
            return jsonify({"error": "Fields cannot be empty or whitespace only."}), 400
        if priority not in ["High", "Medium", "Low"]:
            return jsonify({"error": "Invalid priority value."}), 400

        image_url = ""
        if "image" in request.files:
            file = request.files["image"]
            if file.filename != "":
                try:
                    upload_result = cloudinary.uploader.upload(file, folder="iie_issues")
                    image_url = upload_result.get("secure_url", "")
                except Exception as e:
                    print(f"Cloudinary upload error: {e}")

        issue = {
            "title": title,
            "category": category,
            "priority": priority,
            "description": description,
            "location": location,
            "image_url": image_url,
            "owner_id": session.get("id", "unknown"),
            "status": "Pending",
            "created_at": datetime.now(timezone.utc),
        }
        issues_collection.insert_one(issue)
        issue["_id"] = str(issue["_id"])
        issue["id"] = issue["_id"]
        log_activity("issue_created", issue=issue, details="Reported by student/faculty")
        issue["created_at"] = _to_iso(issue.get("created_at"))
        return jsonify({"success": True, "message": "Issue reported successfully", "issue": issue}), 201

    except pymongo.errors.PyMongoError:
        return jsonify({"error": "Database write failed. Please try again later."}), 500
    except Exception:
        return jsonify({"error": "An unexpected error occurred."}), 500


@issues_bp.route("/issues/<string:issue_id>", methods=["DELETE"])
def delete_issue(issue_id):
    if "user_id" not in session or (session.get("role") or "").lower() not in ["student", "faculty"]:
        return jsonify({"error": "Unauthorized"}), 401

    issues_collection = get_col("issues_collection")
    owner_id = session["id"]
    try:
        oid = ObjectId(issue_id)
    except Exception:
        return jsonify({"error": "Invalid issue ID"}), 400

    existing_issue = issues_collection.find_one({"_id": oid, "owner_id": owner_id})
    if existing_issue:
        log_activity(
            "issue_deleted",
            issue=existing_issue,
            details=f"Deleted by {session.get('name') or session.get('user_id')}",
        )
    issues_collection.delete_one({"_id": oid, "owner_id": owner_id})
    return jsonify({"success": True})


@issues_bp.route("/issues/<string:issue_id>/verify", methods=["POST"])
def verify_resolution(issue_id):
    if "user_id" not in session or (session.get("role") or "").lower() not in ["student", "faculty"]:
        return jsonify({"error": "Unauthorized"}), 401

    issues_collection = get_col("issues_collection")
    data = request.get_json(silent=True) or {}
    action = data.get("action")
    owner_id = session["id"]

    try:
        oid = ObjectId(issue_id)
    except Exception:
        return jsonify({"error": "Invalid issue ID"}), 400

    issue = issues_collection.find_one({"_id": oid, "owner_id": owner_id})
    if not issue:
        return jsonify({"error": "Issue not found"}), 404
    if issue.get("status") != "Review Pending":
        return jsonify({"error": "Issue is not ready for student review yet."}), 400

    final_status = "Resolved" if action == "confirm" else "In Progress"
    issues_collection.update_one({"_id": oid, "owner_id": owner_id}, {"$set": {"status": final_status}})
    issue["status"] = final_status
    log_activity("student_verified", issue=issue, details=f"Student {action}ed resolution -> {final_status}")
    return jsonify({"success": True, "status": final_status})


@issues_bp.route("/issues/<string:issue_id>/status", methods=["PUT"])
def update_status(issue_id):
    if "user_id" not in session or session.get("role") != "admin":
        return jsonify({"error": "Unauthorized"}), 401

    issues_collection = get_col("issues_collection")
    data = request.get_json(silent=True)
    new_status = data.get("status")

    try:
        oid = ObjectId(issue_id)
    except Exception:
        return jsonify({"error": "Invalid issue ID"}), 400

    existing = issues_collection.find_one({"_id": oid})
    issues_collection.update_one({"_id": oid}, {"$set": {"status": new_status}})
    if existing:
        existing["status"] = new_status
        log_activity("status_changed", issue=existing, details=f"Admin changed status to {new_status}")
    return jsonify({"success": True})
