"""Maintenance workers dispatch, Cloudinary voice upload & worker tasks Blueprint."""
from bson.objectid import ObjectId
import cloudinary.uploader
from flask import Blueprint, jsonify, request, session

try:
    from core.db_access import get_col
    from utils.audit import log_activity
    from utils.serializers import _to_iso
except ImportError:
    from backend.core.db_access import get_col
    from backend.utils.audit import log_activity
    from backend.utils.serializers import _to_iso

workers_bp = Blueprint("workers", __name__)


def _resolve_session_worker(users_collection):
    worker = users_collection.find_one({
        "$or": [{"user_id": session["user_id"]}, {"student_id": session["user_id"]}]
    })
    if not worker and session.get("id"):
        try:
            worker = users_collection.find_one({"_id": ObjectId(session["id"])})
        except Exception:
            worker = None
    return worker


@workers_bp.route("/workers", methods=["GET"])
def get_workers():
    users_collection = get_col("users_collection")
    workers = users_collection.find({"role": "worker"})
    return jsonify({
        "workers": [
            {
                "id": str(w["_id"]),
                "_id": str(w["_id"]),
                "name": w.get("name"),
                "user_id": w.get("user_id") or w.get("student_id"),
                "student_id": w.get("student_id") or w.get("user_id"),
                "role": w.get("role", "worker"),
                "category": w.get("category") or w.get("department") or "General",
                "department": w.get("category") or w.get("department") or "General",
            }
            for w in workers
        ]
    })


@workers_bp.route("/upload_voice", methods=["POST"])
def upload_voice():
    if "user_id" not in session or session.get("role") != "admin":
        return jsonify({"error": "Unauthorized"}), 401
    if "audio" not in request.files:
        return jsonify({"error": "No audio file provided"}), 400
    try:
        audio_file = request.files["audio"]
        if not audio_file or audio_file.filename == "":
            return jsonify({"error": "Empty audio file"}), 400
        upload_result = cloudinary.uploader.upload(
            audio_file,
            resource_type="auto",
            folder="iie_voice_notes",
        )
        secure_url = upload_result.get("secure_url")
        if not secure_url:
            return jsonify({"error": "Audio upload returned no URL"}), 500
        return jsonify({"success": True, "url": secure_url})
    except Exception as e:
        print(f"Error uploading audio: {e}")
        return jsonify({"error": "Voice upload failed. Please check Cloudinary configuration."}), 500


@workers_bp.route("/issues/<string:issue_id>/assign", methods=["POST"])
def assign_worker(issue_id):
    if "user_id" not in session or session.get("role") != "admin":
        return jsonify({"error": "Unauthorized"}), 401

    users_collection = get_col("users_collection")
    issues_collection = get_col("issues_collection")

    data = request.get_json(silent=True) or {}
    worker_id = data.get("worker_id")
    if not worker_id:
        return jsonify({"error": "Worker ID is required"}), 400

    try:
        worker_oid = ObjectId(worker_id)
        issue_oid = ObjectId(issue_id)
    except Exception:
        return jsonify({"error": "Invalid ID format"}), 400

    worker = users_collection.find_one({"_id": worker_oid})
    if not worker:
        return jsonify({"error": "Worker not found"}), 404

    update_data = {
        "assigned_to": worker.get("name") or worker.get("user_id") or "Worker",
        "assigned_worker_id": str(worker["_id"]),
        "status": "Assigned",
    }
    if data.get("voice_note_url"):
        update_data["voice_note_url"] = data.get("voice_note_url")

    existing_issue = issues_collection.find_one({"_id": issue_oid})
    issues_collection.update_one({"_id": issue_oid}, {"$set": update_data})
    if existing_issue:
        existing_issue.update(update_data)
        log_activity("issue_assigned", issue=existing_issue, details=f"Assigned to worker {update_data['assigned_to']}")
    return jsonify({"success": True})


@workers_bp.route("/worker/tasks", methods=["GET"])
def get_worker_tasks():
    if "user_id" not in session or (session.get("role") or "").lower() != "worker":
        return jsonify({"error": "Unauthorized"}), 401

    users_collection = get_col("users_collection")
    issues_collection = get_col("issues_collection")

    worker = _resolve_session_worker(users_collection)
    if not worker:
        return jsonify({"error": "Worker not found"}), 404

    tasks_cursor = issues_collection.find({"assigned_worker_id": str(worker["_id"])}).sort("_id", -1)
    tasks = []
    for t in tasks_cursor:
        task_dict = dict(t)
        task_dict["id"] = str(t["_id"])
        task_dict["_id"] = str(t["_id"])
        for tf in ("created_at", "updated_at"):
            if tf in task_dict and task_dict[tf] is not None:
                task_dict[tf] = _to_iso(task_dict[tf])
        tasks.append(task_dict)
    return jsonify({"tasks": tasks})


@workers_bp.route("/worker/tasks/<string:task_id>/status", methods=["PUT"])
def update_task_status(task_id):
    if "user_id" not in session or (session.get("role") or "").lower() != "worker":
        return jsonify({"error": "Unauthorized"}), 401

    users_collection = get_col("users_collection")
    issues_collection = get_col("issues_collection")

    data = request.get_json(silent=True) or {}
    new_status = data.get("status")
    if new_status not in ["In Progress", "Worker Done"]:
        return jsonify({"error": "Workers can only mark tasks as In Progress or Worker Done."}), 400

    worker = _resolve_session_worker(users_collection)
    if not worker:
        return jsonify({"error": "Worker not found"}), 404

    try:
        task_oid = ObjectId(task_id)
    except Exception:
        return jsonify({"error": "Invalid task ID"}), 400

    task = issues_collection.find_one({"_id": task_oid, "assigned_worker_id": str(worker["_id"])})
    if not task:
        return jsonify({"error": "Task not found or not assigned to you"}), 404

    issues_collection.update_one({"_id": task_oid}, {"$set": {"status": new_status}})
    task["status"] = new_status
    log_activity("worker_status_changed", issue=task, details=f"Worker marked status as {new_status}")
    return jsonify({"success": True, "status": new_status})
