import json
from datetime import UTC, datetime


def log_event(event: str, **fields: object) -> None:
    record = {
        "timestamp": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "event": event,
        **fields,
    }
    print(json.dumps(record, default=str, separators=(",", ":"), sort_keys=True), flush=True)
