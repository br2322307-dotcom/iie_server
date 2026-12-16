import logging
from collections import deque

# Configure a logger for the backend
logger = logging.getLogger('backend')
logger.setLevel(logging.INFO)


class RingBufferHandler(logging.Handler):
    """Thread-safe in-memory ring buffer that retains recent records without dropping on ERROR."""

    def __init__(self, capacity=100):
        super().__init__()
        self.buffer = deque(maxlen=capacity)

    def emit(self, record):
        self.buffer.append(record)


memory_handler = RingBufferHandler(capacity=100)
memory_handler.setLevel(logging.INFO)
if not any(isinstance(h, RingBufferHandler) for h in logger.handlers):
    logger.addHandler(memory_handler)


def get_recent_errors():
    """Return recent error/warning records as a list of plain dicts, stripping secrets."""
    records = []
    for record in list(memory_handler.buffer):
        if record.levelno < logging.WARNING:
            continue
        rec = {
            "level": record.levelname,
            "message": record.getMessage(),
            "time": record.created,
            "module": record.module,
            "func": record.funcName,
        }
        # Simple sanitisation - drop any field that looks like a secret
        if any(secret in rec["message"].lower() for secret in ["password", "secret", "token", "key"]):
            continue
        records.append(rec)
    # Return newest first
    return list(reversed(records))
