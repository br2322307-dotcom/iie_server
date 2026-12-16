"""Monthly audit & analytics report Blueprint (/admin/monthly_report)."""
from flask import Blueprint, jsonify, request, session

try:
    from services.report_service import generate_monthly_report_data
except ImportError:
    from backend.services.report_service import generate_monthly_report_data

reports_bp = Blueprint("reports", __name__)


@reports_bp.route("/admin/monthly_report", methods=["GET"])
def admin_monthly_report():
    if "user_id" not in session or session.get("role") != "admin":
        return jsonify({"error": "Unauthorized"}), 401

    requested_month = (request.args.get("month") or "").strip()
    try:
        tz_offset = int(request.args.get("tz_offset", 0))
    except (TypeError, ValueError):
        tz_offset = 0

    return jsonify(generate_monthly_report_data(requested_month, tz_offset))
