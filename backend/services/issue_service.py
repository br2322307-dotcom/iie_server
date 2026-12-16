"""Issue domain service with O(1) batch reporter enrichment and single-query dashboard fetch."""
from bson.objectid import ObjectId

try:
    from core.db_access import get_col
    from utils.serializers import format_document
except ImportError:
    from backend.core.db_access import get_col
    from backend.utils.serializers import format_document


def fetch_student_dashboard_issues(owner_id: str):
    """Fetch campus issues in 1 MongoDB query and partition `my_issues` in O(N)."""
    issues_collection = get_col("issues_collection")
    all_issues = [format_document(doc) for doc in issues_collection.find().sort("_id", -1)]
    my_issues = [doc for doc in all_issues if doc.get("owner_id") == owner_id]
    return all_issues, my_issues


def fetch_admin_issues_with_reporters():
    """Fetch all issues and attach `student_id` via 1 batch $in query (avoids N+1 DB calls)."""
    issues_collection = get_col("issues_collection")
    users_collection = get_col("users_collection")

    issues_list = [format_document(doc) for doc in issues_collection.find().sort("_id", -1)]

    unique_oids = []
    seen_ids = set()
    for item in issues_list:
        raw_oid = item.get("owner_id")
        if raw_oid and raw_oid not in seen_ids:
            try:
                unique_oids.append(ObjectId(raw_oid))
                seen_ids.add(raw_oid)
            except Exception:
                pass

    owner_map = {}
    if unique_oids and users_collection is not None:
        for u in users_collection.find({"_id": {"$in": unique_oids}}, {"student_id": 1}):
            owner_map[str(u["_id"])] = u.get("student_id", "Unknown")

    for item in issues_list:
        raw_oid = item.get("owner_id")
        item["student_id"] = owner_map.get(raw_oid, "Unknown") if raw_oid else "Unknown"

    return issues_list
