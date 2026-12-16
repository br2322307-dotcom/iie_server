"""Shared in-memory LiveSync sequence and O(1) DB metadata snapshot cache."""
import time
from datetime import datetime, timezone

LIVE_STATE = {
    "seq": 1,
    "updated_at": datetime.now(timezone.utc).isoformat(),
    "last_cache_reload": datetime.now(timezone.utc).isoformat(),
}

_PULSE_DB_SNAPSHOT = {
    "ts": 0.0,
    "sig": "0|0|0",
}


def bump_live_state():
    """Increment live version sequence and invalidate cached DB metadata snapshot."""
    LIVE_STATE["seq"] += 1
    LIVE_STATE["updated_at"] = datetime.now(timezone.utc).isoformat()
    _PULSE_DB_SNAPSHOT["ts"] = 0.0


def reset_live_state():
    """Reset sequence counters and snapshot timestamps after a full system reset."""
    now_iso = datetime.now(timezone.utc).isoformat()
    LIVE_STATE["seq"] = 1
    LIVE_STATE["updated_at"] = now_iso
    LIVE_STATE["last_cache_reload"] = now_iso
    _PULSE_DB_SNAPSHOT["sig"] = "0|0|0"
    _PULSE_DB_SNAPSHOT["ts"] = 0.0
    return now_iso
