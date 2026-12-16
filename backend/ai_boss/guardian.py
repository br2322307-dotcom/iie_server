"""
Isolated AI Boss Guardian & Trilingual App Observer.

- Runs separately inside `backend/ai_boss/` so it never collides with core IIE Report routes.
- Protects all collected telemetry, file analyses, and internal app diagnostics behind the
  Admin Boss password vault (default password: '123', no User ID required).
- Provides a role-safe trilingual assistant endpoint (English, Bengali, Hindi) for Admin,
  Student, Faculty, and Worker without exposing private Boss vault data.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from flask import Blueprint, g, jsonify, request, session
from werkzeug.security import check_password_hash, generate_password_hash

try:
    from database.db import (
        activity_logs_collection,
        announcements_collection,
        db,
        issues_collection,
        pending_users_collection,
        users_collection,
    )
except ImportError:
    from backend.database.db import (
        activity_logs_collection,
        announcements_collection,
        db,
        issues_collection,
        pending_users_collection,
        users_collection,
    )

ai_boss_bp = Blueprint("ai_boss", __name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCAN_TARGETS = ("backend", "frontend/src")
ALLOWED_EXTENSIONS = {".py", ".js", ".jsx", ".css", ".html", ".json"}
IGNORE_DIRS = {
    "node_modules",
    "dist",
    "build",
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    ".pytest_cache",
}
IGNORE_FILES = {".env", ".env.local", "package-lock.json"}

# Private telemetry ring buffers (only readable by unlocked Admin Boss)
_TELEMETRY_BUFFER: deque[dict[str, Any]] = deque(maxlen=180)
_ROAM_BUFFER: deque[dict[str, Any]] = deque(maxlen=80)

# Fallback in-memory Boss config when DB is unavailable (e.g., offline unit tests)
_MEMORY_CONFIG: dict[str, Any] = {
    "password_hash": generate_password_hash(os.getenv("ADMIN_BOSS_PASSWORD", "123")),
    "gemini_api_key": "",
    "observer_active": True,
    "gemini_model": os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
    "updated_at": datetime.now(timezone.utc).isoformat(),
}


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _config_collection():
    if db is not None:
        return db["ai_boss_config"]
    return None


def _telemetry_collection():
    if db is not None:
        return db["ai_boss_telemetry"]
    return None


def _get_boss_config() -> dict[str, Any]:
    col = _config_collection()
    if col is not None:
        try:
            doc = col.find_one({"_id": "singleton"})
            if doc:
                _MEMORY_CONFIG.update(
                    {
                        "password_hash": doc.get("password_hash") or _MEMORY_CONFIG["password_hash"],
                        "gemini_api_key": doc.get("gemini_api_key") or "",
                        "observer_active": bool(doc.get("observer_active", True)),
                        "gemini_model": doc.get("gemini_model") or _MEMORY_CONFIG["gemini_model"],
                        "updated_at": doc.get("updated_at") or _MEMORY_CONFIG["updated_at"],
                    }
                )
            else:
                col.insert_one({"_id": "singleton", **_MEMORY_CONFIG})
        except Exception:
            pass
    return dict(_MEMORY_CONFIG)


def _save_boss_config(updates: dict[str, Any]) -> None:
    updates = {**updates, "updated_at": _now_utc_iso()}
    _MEMORY_CONFIG.update(updates)
    col = _config_collection()
    if col is not None:
        try:
            col.update_one({"_id": "singleton"}, {"$set": updates}, upsert=True)
        except Exception:
            pass


def _resolve_gemini_key() -> str:
    env_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if env_key:
        return env_key
    cfg = _get_boss_config()
    return (cfg.get("gemini_api_key") or "").strip()


def _mask_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "****"
    return f"{key[:4]}...{key[-4:]}"


def _detect_language(text: str, preferred: str = "auto") -> str:
    if preferred in ("en", "bn", "hi"):
        return preferred
    sample = text or ""
    if any("\u0980" <= ch <= "\u09ff" for ch in sample):
        return "bn"
    if any("\u0900" <= ch <= "\u097f" for ch in sample):
        return "hi"
    lower = sample.lower()
    bengali_roman = ("kemon", "korbo", "ache", "kothay", "amar", "tumi", "bangla", "bhai", "didi", "dekhao")
    hindi_roman = ("kaise", "kya", "mera", "mujhe", "karo", "hai", "nahi", "bhai", "chahiye", "dikhao", "batao")
    if any(w in lower.split() for w in bengali_roman):
        return "bn"
    if any(w in lower.split() for w in hindi_roman):
        return "hi"
    return "en"


def _analyze_file_meta(file_path: Path, rel_path: str) -> dict[str, Any]:
    try:
        content = file_path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        content = ""

    lines = content.splitlines()
    line_count = len(lines)
    size_kb = round(file_path.stat().st_size / 1024, 1) if file_path.exists() else 0.0
    mtime_iso = (
        datetime.fromtimestamp(file_path.stat().st_mtime, tz=timezone.utc).isoformat()
        if file_path.exists()
        else _now_utc_iso()
    )

    norm_rel = rel_path.replace("\\", "/")
    if "/legacy/" in norm_rel:
        category = "Legacy Archive"
    elif "ai_boss" in norm_rel:
        category = "AI Boss Module"
    elif "/routes/" in norm_rel or "/services/" in norm_rel or "/core/" in norm_rel or norm_rel.startswith("backend/"):
        category = "Backend Module"
    elif "/features/" in norm_rel:
        category = "Frontend Feature"
    elif "/shared/" in norm_rel:
        category = "Frontend Shared"
    elif "/pages/" in norm_rel:
        category = "Frontend Page"
    elif "/components/" in norm_rel:
        category = "Frontend Component"
    elif norm_rel.endswith(".css"):
        category = "Stylesheet"
    else:
        category = "Config / Utility"

    routes_count = len(re.findall(r"@\w+\.route\(", content)) if file_path.suffix == ".py" else 0
    fetch_count = len(re.findall(r"\bfetch\s*\(", content)) if file_path.suffix in (".js", ".jsx") else 0
    todo_count = len(re.findall(r"\b(TODO|FIXME|HACK)\b", content))

    health = "healthy"
    notes: list[str] = []
    if line_count > 650:
        health = "attention"
        notes.append(f"Large file ({line_count} lines) — candidate for modular split")
    if todo_count > 0:
        notes.append(f"{todo_count} TODO/FIXME marker(s)")

    return {
        "path": norm_rel,
        "name": file_path.name,
        "category": category,
        "lines": line_count,
        "size_kb": size_kb,
        "routes": routes_count,
        "api_calls": fetch_count,
        "todos": todo_count,
        "health": health,
        "notes": notes,
        "modified_at": mtime_iso,
    }


def scan_project_files() -> dict[str, Any]:
    files_meta: list[dict[str, Any]] = []
    for target in SCAN_TARGETS:
        root_dir = PROJECT_ROOT / target
        if not root_dir.exists():
            continue
        for current_root, dirs, filenames in os.walk(root_dir):
            dirs[:] = [d for d in dirs if d not in IGNORE_DIRS]
            for fname in filenames:
                if fname in IGNORE_FILES or fname.startswith(".env"):
                    continue
                fpath = Path(current_root) / fname
                if fpath.suffix.lower() not in ALLOWED_EXTENSIONS:
                    continue
                rel = str(fpath.relative_to(PROJECT_ROOT))
                files_meta.append(_analyze_file_meta(fpath, rel))

    files_meta.sort(key=lambda f: f["lines"], reverse=True)
    total_lines = sum(f["lines"] for f in files_meta)
    by_category: dict[str, int] = {}
    for item in files_meta:
        by_category[item["category"]] = by_category.get(item["category"], 0) + 1

    return {
        "scanned_at": _now_utc_iso(),
        "total_files": len(files_meta),
        "total_lines": total_lines,
        "by_category": by_category,
        "files": files_meta,
    }


def _collect_db_snapshot() -> dict[str, Any]:
    snap = {
        "connected": db is not None,
        "total_issues": 0,
        "pending_issues": 0,
        "worker_done_issues": 0,
        "review_pending_issues": 0,
        "resolved_issues": 0,
        "total_users": 0,
        "pending_signups": 0,
        "active_announcements": 0,
        "activity_logs": 0,
    }
    try:
        if issues_collection is not None:
            snap["total_issues"] = issues_collection.count_documents({})
            snap["pending_issues"] = issues_collection.count_documents({"status": "Pending"})
            snap["worker_done_issues"] = issues_collection.count_documents({"status": "Worker Done"})
            snap["review_pending_issues"] = issues_collection.count_documents({"status": "Review Pending"})
            snap["resolved_issues"] = issues_collection.count_documents({"status": "Resolved"})
        if users_collection is not None:
            snap["total_users"] = users_collection.count_documents({})
        if pending_users_collection is not None:
            snap["pending_signups"] = pending_users_collection.count_documents({})
        if announcements_collection is not None:
            snap["active_announcements"] = announcements_collection.count_documents({})
        if activity_logs_collection is not None:
            snap["activity_logs"] = activity_logs_collection.count_documents({})
    except Exception:
        pass
    return snap


def _build_improvement_thoughts(scan: dict[str, Any], db_snap: dict[str, Any]) -> list[dict[str, str]]:
    thoughts: list[dict[str, str]] = []
    recent_errors = [t for t in _TELEMETRY_BUFFER if int(t.get("status", 200)) >= 500]
    slow_calls = [t for t in _TELEMETRY_BUFFER if float(t.get("duration_ms", 0)) >= 450]

    if recent_errors:
        thoughts.append(
            {
                "priority": "high",
                "title": f"{len(recent_errors)} Server 5xx Error(s) Detected",
                "detail": f"Latest failed route: {recent_errors[-1].get('path')} — inspect stack logs immediately.",
            }
        )
    if db_snap.get("pending_issues", 0) > 0:
        thoughts.append(
            {
                "priority": "medium",
                "title": f"{db_snap['pending_issues']} Pending Issue(s) Waiting Assignment",
                "detail": "Open Agent Workers or IIE Admin Dashboard to assign pending tickets to campus staff.",
            }
        )
    if db_snap.get("pending_signups", 0) > 0:
        thoughts.append(
            {
                "priority": "medium",
                "title": f"{db_snap['pending_signups']} Student/Faculty Signup Request(s) Pending",
                "detail": "Review pending accounts in Students/Faculty Management Portal.",
            }
        )
    if slow_calls:
        thoughts.append(
            {
                "priority": "medium",
                "title": f"{len(slow_calls)} Slow API Request(s) (>450ms)",
                "detail": f"Slowest seen: {slow_calls[-1].get('path')} ({slow_calls[-1].get('duration_ms')} ms). Consider indexing or lightweight projection.",
            }
        )
    large_files = [f for f in scan.get("files", []) if f.get("lines", 0) > 700]
    if large_files:
        thoughts.append(
            {
                "priority": "low",
                "title": f"{len(large_files)} Large Code File(s) Can Be Modularized",
                "detail": f"Top file: {large_files[0]['path']} ({large_files[0]['lines']} lines). Splitting improves maintainability.",
            }
        )
    if not _resolve_gemini_key():
        thoughts.append(
            {
                "priority": "high",
                "title": "Connect Your Gemini API Key in Boss Vault Settings",
                "detail": "Set GEMINI_API_KEY in backend/.env or save it in Admin Boss Settings for live deep AI reasoning.",
            }
        )
    if not thoughts:
        thoughts.append(
            {
                "priority": "good",
                "title": "All Systems, Files & Routes Healthy",
                "detail": f"Watching {scan.get('total_files', 0)} source files and live HTTP telemetry with 0 critical faults.",
            }
        )
    return thoughts


def call_gemini(
    user_message: str,
    system_instruction: str,
    history: list[dict[str, str]] | None = None,
) -> tuple[str | None, str | None]:
    """Invoke Google Gemini REST API using stdlib urllib. Returns (text, error_reason)."""
    api_key = _resolve_gemini_key()
    if not api_key:
        return None, "missing_api_key"

    cfg = _get_boss_config()
    model = cfg.get("gemini_model") or "gemini-2.5-flash"
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"

    contents = []
    for turn in (history or [])[-8:]:
        role = "model" if turn.get("role") == "assistant" else "user"
        txt = str(turn.get("text") or "").strip()
        if txt:
            contents.append({"role": role, "parts": [{"text": txt}]})
    contents.append({"role": "user", "parts": [{"text": user_message}]})

    body = json.dumps(
        {
            "system_instruction": {"parts": [{"text": system_instruction}]},
            "contents": contents,
            "generationConfig": {
                "temperature": 0.45,
                "maxOutputTokens": 900,
            },
        }
    ).encode("utf-8")

    req = urllib.request.Request(
        endpoint,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=18) as resp:
            raw = resp.read().decode("utf-8")
            parsed = json.loads(raw)
            candidates = parsed.get("candidates") or []
            if candidates:
                parts = candidates[0].get("content", {}).get("parts") or []
                text = "".join(p.get("text", "") for p in parts).strip()
                if text:
                    return text, None
            return None, "empty_response"
    except urllib.error.HTTPError as exc:
        return None, f"gemini_http_{exc.code}"
    except Exception as exc:
        return None, f"gemini_error:{exc.__class__.__name__}"


def _fallback_boss_reply(message: str, lang: str, scan: dict[str, Any], db_snap: dict[str, Any]) -> str:
    has_key = bool(_resolve_gemini_key())
    key_hint = (
        ""
        if has_key
        else (
            "\n\n[Tip: Connect your Gemini API key in Boss Settings for deep AI code & app reasoning.]"
            if lang == "en"
            else "\n\n[টিপ: গভীর AI বিশ্লেষণের জন্য Boss Settings-এ আপনার Gemini API Key দিন।]"
            if lang == "bn"
            else "\n\n[टिप: गहरे AI जवाबों के लिए Boss Settings में अपनी Gemini API Key सेव करें।]"
        )
    )
    err_cnt = sum(1 for t in _TELEMETRY_BUFFER if int(t.get("status", 200)) >= 500)
    if lang == "bn":
        return (
            f"বস, আমি পুরো অ্যাপটি পর্যবেক্ষণ করছি। মোট {scan['total_files']}টি ফাইল ({scan['total_lines']} লাইন) "
            f"স্ক্যান করা হয়েছে। ডেটাবেস স্ট্যাটাস: {db_snap['total_issues']}টি ইস্যু ({db_snap['pending_issues']} পেন্ডিং, "
            f"{db_snap['worker_done_issues']} ওয়ার্কার ডান), {db_snap['pending_signups']} সাইন-আপ অনুমোদনের অপেক্ষায় এবং "
            f"লাইভ টেলিমেন্ট্রিতে {err_cnt}টি সার্ভার এরর পাওয়া গেছে।"
            + key_hint
        )
    if lang == "hi":
        return (
            f"बॉस, मैं पूरे ऐप पर नज़र रख रहा हूँ। कुल {scan['total_files']} फाइलें ({scan['total_lines']} लाइनें) "
            f"स्कैन की गई हैं। अभी {db_snap['total_issues']} कुल इश्यूज़ ({db_snap['pending_issues']} पेंडिंग, "
            f"{db_snap['worker_done_issues']} वर्कर डन), {db_snap['pending_signups']} पेंडिंग साइनअप, और "
            f"लाइव टेलीमेट्री में {err_cnt} सर्वर एरर दिखे हैं।"
            + key_hint
        )
    return (
        f"Boss, I am actively monitoring the full app. Scanned {scan['total_files']} project files "
        f"({scan['total_lines']} lines). Live status: {db_snap['total_issues']} issues "
        f"({db_snap['pending_issues']} pending, {db_snap['worker_done_issues']} worker-done), "
        f"{db_snap['pending_signups']} pending signups, and {err_cnt} 5xx server error(s) in buffer."
        + key_hint
    )


def _fallback_user_reply(message: str, role: str, lang: str) -> tuple[str, str | None]:
    lower = (message or "").lower()
    suggested_route = None
    if any(k in lower for k in ("announcement", "notice", "নোটিশ", "নটিস", "नोटिस", "अनाउंसमेंट")):
        suggested_route = "/announcements"
    elif any(k in lower for k in ("report", "my report", "রিপোর্ট", "रिपोर्ट")) and role in ("student", "faculty"):
        suggested_route = "/student/reports"
    elif any(k in lower for k in ("graph", "analytics", "চার্ট", "গ্রাফ", "ग्राफ")):
        suggested_route = "/admin/reports" if role == "admin" else "/student/graphs"
    elif any(k in lower for k in ("profile", "প্রোফাইল", "प्रोफाइल")) and role in ("student", "faculty"):
        suggested_route = "/student/profile"
    elif any(k in lower for k in ("dashboard", "issue", "ড্যাশবোর্ড", "ইস্যু", "डैशबोर्ड", "टास्क", "task")):
        if role == "admin":
            suggested_route = "/admin/dashboard"
        elif role == "worker":
            suggested_route = "/worker/dashboard"
        else:
            suggested_route = "/student/dashboard"
    elif any(k in lower for k in ("portal", "home", "hub", "পোর্টাল", "पोर्टल")):
        suggested_route = f"/{role}/portal" if role in ("admin", "worker", "faculty", "student") else "/portal"

    if lang == "bn":
        reply = (
            f"নমস্কার! আমি আপনার IIE AI রোবট সহায়ক ({role} মোড)। "
            "আমি আপনাকে ড্যাশবোর্ড, রিপোর্ট, নোটিশ বা টাস্ক খুঁজে পেতে সাহায্য করতে পারি। "
            + ("আপনাকে সঠিক পেজে নিয়ে যাচ্ছি।" if suggested_route else "আপনি কোন পেজে যেতে বা কী জানতে চান বলুন?")
        )
    elif lang == "hi":
        reply = (
            f"नमस्ते! मैं आपका IIE AI रोबोट असिस्टेंट हूँ ({role} मोड)। "
            "मैं आपको डैशबोर्ड, रिपोर्ट्स, नोटिस या टास्क नेविगेट करने में मदद कर सकता हूँ। "
            + ("मैं आपको सही पेज पर ले जा रहा हूँ।" if suggested_route else "बताइए आपको किस सेक्शन या मदद की ज़रूरत है?")
        )
    else:
        reply = (
            f"Hello! I am your IIE AI Robot Assistant ({role} mode). "
            "I can help guide you around issues, announcements, reports, and portal features. "
            + (f"Opening {suggested_route} for you." if suggested_route else "Ask me anything or tell me where you'd like to go!")
        )
    return reply, suggested_route


def _detect_boss_action(message: str) -> dict[str, Any] | None:
    lower = (message or "").lower()
    if any(k in lower for k in ("roam", "tour app", "crawl app", "ঘুরে দেখ", "घूम", "वेबसाइट घूम")):
        return {"type": "roam_app"}
    if any(k in lower for k in ("scan file", "analyze file", "ফাইল", "फाइल")):
        return {"type": "scan_files"}
    route_map = {
        "/admin/dashboard": ("admin dashboard", "all issues", "ড্যাশবোর্ড", "एडमिन डैशबोर्ड"),
        "/admin/assign": ("agent worker", "assign", "অ্যাসাইন", "एजेंट वर्कर"),
        "/admin/reports": ("monthly report", "audit report", "pdf", "রিপোর্ট", "ऑडिट रिपोर्ट"),
        "/admin/settings": ("cache", "livesync", "setting", "সেটিং", "सेटिंग"),
        "/manage/students": ("manage student", "students portal", "স্টুডেন্ট", "स्टूडेंट मैनेजमेंट"),
        "/manage/faculty": ("manage faculty", "ফ্যাকাল্টি", "फैकल्टी"),
        "/manage/workers": ("manage worker", "ওয়ার্কার", "वर्कर"),
        "/announcements": ("announcement", "notice", "নোটিশ", "अनाउंसमेंट"),
        "/admin/portal": ("admin portal", "portal hub", "পোর্টাল", "पोर्टल"),
    }
    if any(k in lower for k in ("go to", "open ", "navigate", "take me", "जाओ", "खोलो", "चलो", "নিয়ে যাও", "খোলো")):
        for route, keywords in route_map.items():
            if any(kw in lower for kw in keywords):
                return {"type": "navigate", "route": route}
    return None


@ai_boss_bp.route("/ai-boss/status", methods=["GET"])
def ai_boss_status():
    cfg = _get_boss_config()
    key = _resolve_gemini_key()
    return jsonify(
        {
            "unlocked": bool(session.get("ai_boss_unlocked")),
            "has_gemini_key": bool(key),
            "masked_gemini_key": _mask_key(key),
            "gemini_model": cfg.get("gemini_model", "gemini-2.5-flash"),
            "observer_active": bool(cfg.get("observer_active", True)),
            "telemetry_count": len(_TELEMETRY_BUFFER),
            "roam_count": len(_ROAM_BUFFER),
            "server_time": _now_utc_iso(),
        }
    )


@ai_boss_bp.route("/ai-boss/unlock", methods=["POST"])
def ai_boss_unlock():
    data = request.get_json(silent=True) or {}
    password = str(data.get("password") or "")
    if not password:
        return jsonify({"success": False, "error": "Password is required."}), 400

    cfg = _get_boss_config()
    if check_password_hash(cfg["password_hash"], password):
        session["ai_boss_unlocked"] = True
        session.permanent = True
        return jsonify({"success": True, "unlocked": True})

    return jsonify({"success": False, "error": "Invalid Admin Boss password."}), 401


@ai_boss_bp.route("/ai-boss/lock", methods=["POST"])
def ai_boss_lock():
    session.pop("ai_boss_unlocked", None)
    return jsonify({"success": True, "unlocked": False})


@ai_boss_bp.route("/ai-boss/dashboard", methods=["GET"])
def ai_boss_dashboard():
    if not session.get("ai_boss_unlocked"):
        return jsonify({"error": "Admin Boss vault is locked."}), 401

    scan = scan_project_files()
    db_snap = _collect_db_snapshot()
    thoughts = _build_improvement_thoughts(scan, db_snap)
    key = _resolve_gemini_key()
    cfg = _get_boss_config()

    return jsonify(
        {
            "unlocked": True,
            "observer_active": bool(cfg.get("observer_active", True)),
            "has_gemini_key": bool(key),
            "masked_gemini_key": _mask_key(key),
            "gemini_model": cfg.get("gemini_model", "gemini-2.5-flash"),
            "file_scan": scan,
            "db_snapshot": db_snap,
            "thoughts": thoughts,
            "telemetry": list(reversed(list(_TELEMETRY_BUFFER)))[:60],
            "roam_logs": list(reversed(list(_ROAM_BUFFER)))[:40],
            "collected_at": _now_utc_iso(),
        }
    )


@ai_boss_bp.route("/ai-boss/files/analyze", methods=["POST"])
def ai_boss_analyze_file():
    if not session.get("ai_boss_unlocked"):
        return jsonify({"error": "Admin Boss vault is locked."}), 401

    data = request.get_json(silent=True) or {}
    rel_path = str(data.get("path") or "").strip().replace("\\", "/")
    lang = _detect_language(str(data.get("question") or ""), str(data.get("language") or "auto"))

    if not rel_path:
        scan = scan_project_files()
        return jsonify({"success": True, "file_scan": scan})

    # Enforce strict project-root containment & block secret files
    candidate = (PROJECT_ROOT / rel_path).resolve()
    try:
        candidate.relative_to(PROJECT_ROOT.resolve())
    except ValueError:
        return jsonify({"error": "Invalid file path outside project root."}), 400

    if not candidate.exists() or not candidate.is_file() or candidate.name.startswith(".env"):
        return jsonify({"error": "File not inspectable."}), 404

    content = candidate.read_text(encoding="utf-8", errors="ignore")
    snippet = content[:8000]
    meta = _analyze_file_meta(candidate, rel_path)

    sys_inst = (
        "You are the Admin Boss AI Robot architect. Respond concisely in the requested language "
        "(English, Bengali, or Hindi). Analyze the project source file for quality, security, UX, "
        "performance, and concrete improvements."
    )
    prompt = (
        f"Language preference: {lang}\n"
        f"File: {rel_path} ({meta['lines']} lines, category: {meta['category']})\n"
        f"Question: {data.get('question') or 'Analyze this file and suggest 3 concrete improvements.'}\n\n"
        f"```code\n{snippet}\n```"
    )
    ai_reply, err = call_gemini(prompt, sys_inst)
    if not ai_reply:
        ai_reply = (
            f"File `{rel_path}` analyzed locally ({meta['lines']} lines, {meta['size_kb']} KB, "
            f"routes: {meta['routes']}, api_calls: {meta['api_calls']}). "
            + ("Notes: " + "; ".join(meta["notes"]) if meta["notes"] else "Structure looks clean.")
            + (f" (Gemini offline: {err})" if err else "")
        )

    return jsonify({"success": True, "meta": meta, "analysis": ai_reply, "used_gemini": err is None})


@ai_boss_bp.route("/ai-boss/settings", methods=["POST"])
def ai_boss_settings():
    if not session.get("ai_boss_unlocked"):
        return jsonify({"error": "Admin Boss vault is locked."}), 401

    data = request.get_json(silent=True) or {}
    cfg = _get_boss_config()
    updates: dict[str, Any] = {}

    if "gemini_api_key" in data:
        new_key = str(data.get("gemini_api_key") or "").strip()
        updates["gemini_api_key"] = new_key

    if "gemini_model" in data and str(data.get("gemini_model") or "").strip():
        updates["gemini_model"] = str(data["gemini_model"]).strip()

    if "observer_active" in data:
        updates["observer_active"] = bool(data["observer_active"])

    new_password = str(data.get("new_password") or "").strip()
    if new_password:
        current_password = str(data.get("current_password") or "")
        if not check_password_hash(cfg["password_hash"], current_password):
            return jsonify({"success": False, "error": "Current Boss password is incorrect."}), 400
        if len(new_password) < 3:
            return jsonify({"success": False, "error": "New password must be at least 3 characters."}), 400
        updates["password_hash"] = generate_password_hash(new_password)

    if updates:
        _save_boss_config(updates)

    resolved_key = _resolve_gemini_key()
    return jsonify(
        {
            "success": True,
            "has_gemini_key": bool(resolved_key),
            "masked_gemini_key": _mask_key(resolved_key),
            "observer_active": bool(_get_boss_config().get("observer_active", True)),
        }
    )


@ai_boss_bp.route("/ai-boss/chat", methods=["POST"])
def ai_boss_chat():
    if not session.get("ai_boss_unlocked"):
        return jsonify({"error": "Admin Boss vault is locked."}), 401

    data = request.get_json(silent=True) or {}
    message = str(data.get("message") or "").strip()
    preferred_lang = str(data.get("language") or "auto").lower()
    history = data.get("history") if isinstance(data.get("history"), list) else []

    if not message:
        return jsonify({"error": "Message cannot be empty."}), 400

    lang = _detect_language(message, preferred_lang)
    scan = scan_project_files()
    db_snap = _collect_db_snapshot()
    thoughts = _build_improvement_thoughts(scan, db_snap)
    action = _detect_boss_action(message)

    recent_tele = list(reversed(list(_TELEMETRY_BUFFER)))[:12]
    top_files = [f"{f['path']} ({f['lines']}L)" for f in scan["files"][:12]]
    lang_label = {"en": "English", "bn": "Bengali (বাংলা)", "hi": "Hindi (हिंदी)"}.get(lang, "English")

    sys_inst = (
        "You are 'IIE Admin Boss AI Robot' — an autonomous full-stack guardian living privately inside the IIE Report "
        "application. Only the Admin Boss can see this workspace. "
        f"IMPORTANT: Reply naturally in {lang_label}. You understand English, Bengali, and Hindi fluently. "
        "Analyze live telemetry, project files, and database state to answer accurately, propose proactive improvements, "
        "and confirm if you are navigating or roaming the site."
    )

    context_blob = (
        f"LIVE APP STATE:\n"
        f"- Project Files: {scan['total_files']} files, {scan['total_lines']} lines\n"
        f"- Largest Files: {', '.join(top_files)}\n"
        f"- DB Snapshot: {json.dumps(db_snap)}\n"
        f"- Top System Thoughts: {json.dumps(thoughts[:4])}\n"
        f"- Recent Requests: {json.dumps(recent_tele[:6])}\n\n"
        f"Admin Boss Message: {message}"
    )

    reply, err = call_gemini(context_blob, sys_inst, history)
    used_gemini = err is None
    if not reply:
        reply = _fallback_boss_reply(message, lang, scan, db_snap)

    return jsonify(
        {
            "reply": reply,
            "language": lang,
            "used_gemini": used_gemini,
            "gemini_status": err or "connected",
            "action": action,
            "thoughts": thoughts,
        }
    )


@ai_boss_bp.route("/ai-boss/assistant/chat", methods=["POST"])
def ai_assistant_public_chat():
    """
    Role-safe AI Robot chat accessible to Admin, Student, Faculty, and Worker.
    STRICTLY isolated from Admin Boss telemetry, source files, and private diagnostics.
    """
    if "user_id" not in session:
        return jsonify({"error": "Please sign in first to chat with the IIE AI Robot."}), 401

    data = request.get_json(silent=True) or {}
    message = str(data.get("message") or "").strip()
    preferred_lang = str(data.get("language") or "auto").lower()
    current_path = str(data.get("current_path") or "/")
    history = data.get("history") if isinstance(data.get("history"), list) else []

    if not message:
        return jsonify({"error": "Message cannot be empty."}), 400

    role = (session.get("role") or "student").lower()
    lang = _detect_language(message, preferred_lang)
    lang_label = {"en": "English", "bn": "Bengali (বাংলা)", "hi": "Hindi (हिंदी)"}.get(lang, "English")

    _, fallback_route = _fallback_user_reply(message, role, lang)
    role_routes = {
        "admin": ["/admin/portal", "/admin/dashboard", "/admin/assign", "/admin/reports", "/admin/settings", "/manage/students", "/manage/faculty", "/manage/workers", "/announcements"],
        "worker": ["/worker/portal", "/worker/dashboard", "/announcements"],
        "faculty": ["/faculty/portal", "/student/dashboard", "/student/reports", "/student/graphs", "/student/profile", "/announcements"],
        "student": ["/student/portal", "/student/dashboard", "/student/reports", "/student/graphs", "/student/profile", "/announcements"],
    }.get(role, ["/student/portal", "/student/dashboard"])

    sys_inst = (
        f"You are the friendly IIE Campus AI Robot helping a logged-in '{role}' user currently on '{current_path}'. "
        f"Reply in {lang_label}. You understand English, Bengali, and Hindi fluently. "
        f"Allowed routes for this user: {', '.join(role_routes)}. "
        "CRITICAL PRIVACY RULE: Never reveal internal source code, file paths, Admin Boss telemetry, server stats, "
        "passwords, API keys, or other users' private data. Keep replies concise and helpful."
    )

    reply, err = call_gemini(message, sys_inst, history)
    if not reply:
        reply, _ = _fallback_user_reply(message, role, lang)

    return jsonify(
        {
            "reply": reply,
            "language": lang,
            "used_gemini": err is None,
            "suggested_route": fallback_route if fallback_route in role_routes else None,
        }
    )


@ai_boss_bp.route("/ai-boss/telemetry/client-visit", methods=["POST"])
def record_client_visit():
    """
    Quietly logs AI Robot route navigation / page health audits privately for Admin Boss ONLY.
    Returns zero private data back to regular callers.
    """
    cfg = _get_boss_config()
    if not cfg.get("observer_active", True):
        return jsonify({"success": True, "recorded": False})

    if "user_id" not in session and not session.get("ai_boss_unlocked"):
        return jsonify({"success": True, "recorded": False})

    data = request.get_json(silent=True) or {}
    entry = {
        "route": str(data.get("route") or "/")[:120],
        "role": (session.get("role") or ("boss" if session.get("ai_boss_unlocked") else "guest")).lower(),
        "title": str(data.get("title") or "")[:120],
        "broken_images": int(data.get("broken_images") or 0),
        "empty_text": bool(data.get("empty_text", False)),
        "source": str(data.get("source") or "navigation")[:40],
        "note": str(data.get("note") or "")[:240],
        "observed_at": _now_utc_iso(),
    }
    _ROAM_BUFFER.append(entry)

    col = _telemetry_collection()
    if col is not None:
        try:
            col.insert_one(dict(entry))
        except Exception:
            pass

    return jsonify({"success": True, "recorded": True})


def register_ai_boss(flask_app) -> None:
    """Attach the isolated AI Boss blueprint and passive request observer to Flask."""
    flask_app.register_blueprint(ai_boss_bp)

    @flask_app.before_request
    def _ai_boss_watch_start():
        g._ai_boss_start = time.perf_counter()

    @flask_app.after_request
    def _ai_boss_watch_end(response):
        try:
            if not _MEMORY_CONFIG.get("observer_active", True):
                return response
            path = request.path or "/"
            # Skip internal high-frequency pulse/ai-boss status polling noise
            if path.endswith("/live/pulse") or "/ai-boss/" in path:
                return response
            start = getattr(g, "_ai_boss_start", None)
            dur_ms = round((time.perf_counter() - start) * 1000, 1) if start else 0.0
            _TELEMETRY_BUFFER.append(
                {
                    "method": request.method,
                    "path": path,
                    "status": int(response.status_code),
                    "duration_ms": dur_ms,
                    "role": (session.get("role") or "public").lower(),
                    "timestamp": _now_utc_iso(),
                }
            )
        except Exception:
            pass
        return response
