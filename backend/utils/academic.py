"""Academic branch, semester, and year normalization helpers."""
import re

KNOWN_BRANCHES = [
    "AIML", "AI & ML", "CSE", "ECE", "EEE", "EE", "MECH", "ME",
    "CIVIL", "CE", "IT", "DS", "BCA", "MCA", "BBA", "MBA",
]


def infer_branch(user_doc):
    """Return user's explicit branch or infer engineering branch from student_id/user_id prefix."""
    if not user_doc:
        return ""
    explicit = (user_doc.get("branch") or "").strip()
    if explicit:
        return explicit
    uid = (user_doc.get("student_id") or user_doc.get("user_id") or "").strip().upper()
    for br in KNOWN_BRANCHES:
        token = br.replace(" ", "")
        if uid.startswith(token):
            return "AI & ML" if br in ("AIML", "AI & ML") else br
    return ""


def normalize_semester(val):
    """Normalize semester input (e.g. '3', 'Sem 3') to string '1'..'8', or ''."""
    digits = re.sub(r"\D", "", str(val or ""))
    if not digits:
        return ""
    try:
        n = int(digits)
        if 1 <= n <= 8:
            return str(n)
    except (ValueError, TypeError):
        pass
    return ""


def normalize_year(val, semester=None):
    """Normalize academic year ('1'..'4'), or infer from semester ('1'..'8')."""
    digits = re.sub(r"\D", "", str(val or ""))
    if digits:
        try:
            y = int(digits)
            if 1 <= y <= 4:
                return str(y)
        except (ValueError, TypeError):
            pass
    sem = normalize_semester(semester)
    if sem:
        return str((int(sem) - 1) // 2 + 1)
    return ""
