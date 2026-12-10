import json, os, sys, time, uuid
from datetime import datetime

RUN_ID = uuid.uuid4().hex[:8]
_T0 = time.monotonic()

LEVELS = {"DEBUG": 10, "INFO": 20, "ERROR": 40}
_MIN_LEVEL = LEVELS.get(os.environ.get("LOG_LEVEL", "DEBUG").upper(), 10)


def _emit(level, event, description, fields):
    if LEVELS[level] < _MIN_LEVEL:
        return
    record = {
        "ts": datetime.now().astimezone().isoformat(timespec="milliseconds"),
        "t": round(time.monotonic() - _T0, 3),
        "run": RUN_ID,
        "level": level,
        "event": event,
        "description": description,
        **fields,
    }
    print(json.dumps(record, default=str), file=sys.stderr, flush=True)


def debug(event, description="", **fields):
    _emit("DEBUG", event, description, fields)


def info(event, description="", **fields):
    _emit("INFO", event, description, fields)


def error(event, description="", **fields):
    _emit("ERROR", event, description, fields)