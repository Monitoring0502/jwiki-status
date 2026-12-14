import json
from pathlib import Path

base = Path(__file__).resolve().parent.parent / "data"

def read(name):
    return json.loads(
        (base / name).read_text(encoding="utf-8")
    )

status = read("status.json")
guidance = read("guidance.json")
history = read("history.json")
providers = read("providers.json")
notices = read("notices.json")
alerts = read("alerts.json")

stamp = status["updated_at"]

if guidance["updated_at"] != stamp:
    raise SystemExit("Guidance timestamp mismatch")

if not history or history[-1]["time"] != stamp:
    raise SystemExit("History timestamp mismatch")

alerts.sort(key=lambda item: item["time"])
alerts = alerts[-5:]

dashboard = {
    "schema": 1,
    "updated_at": stamp,
    "status": status,
    "guidance": guidance,
    "history": history,
    "providers": providers,
    "notices": notices,
    "alerts": alerts
}

(base / "dashboard.json").write_text(
    json.dumps(
        dashboard,
        ensure_ascii=False,
        separators=(",", ":")
    ),
    encoding="utf-8"
)


print("Dashboard snapshot created:", stamp)
