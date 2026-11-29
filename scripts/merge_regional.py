import os
import json
import re

from pathlib import Path
from datetime import datetime, timezone, timedelta
from public_guidance import build_display

DATA = Path("data")

REGIONAL = Path(
    os.environ.get("RUNNER_TEMP", "/tmp")
) / "jwiki-regional.json"

VALID = {"operational", "degraded", "down"}


def read(path):
    return json.loads(
        path.read_text(encoding="utf-8")
    )


def write(path, data):
    temp = path.with_suffix(".tmp")

    temp.write_text(
        json.dumps(
            data,
            ensure_ascii=False,
            separators=(",", ":")
        ),
        encoding="utf-8"
    )

    temp.replace(path)


def clean_pops(items):
    result = {}

    for pop, value in items.items():
        if not (
            re.fullmatch(r"[A-Z]{3}", pop)
            or pop == "UNKNOWN"
        ):
            continue

        result[pop] = {
            "status": value.get("status", "unknown"),
            "ms": value.get("ms"),
            "max_ms": value.get("max_ms"),
            "samples": value.get("samples", 0)
        }

    return result


def main():
    status = read(DATA / "status.json")
    history = read(DATA / "history.json")

    try:
        regional = read(REGIONAL)
    except (OSError, ValueError):
        regional = {}

    now = datetime.now(timezone.utc)

    try:
        measured = datetime.fromisoformat(
            regional["updated_at"]
        )

        fresh = (
            timedelta(0) <= now - measured
            <= timedelta(minutes=3)
        )

    except (KeyError, TypeError, ValueError):
        fresh = False

    metrics = (
        regional.get("public_metrics", {})
        if fresh else {}
    )

    pop_metrics = (
        regional.get("pop_metrics", {})
        if fresh else {}
    )

    stamp = status.get("updated_at")

    latest = next(
        (
            row for row in reversed(history)
            if row["time"] == stamp
        ),
        None
    )

    if latest is None:
        latest = {
            "time": stamp,
            "services": {}
        }
        history.append(latest)

    for service in status.get("services", []):
        sid = service["id"]
        local = metrics.get(sid, {})

        source = "github"
        count = 0
        max_ms = service.get("response_ms")

        pops = clean_pops(
            pop_metrics.get(sid, {})
        )

        if local.get("status") in VALID:
            service["status"] = local["status"]
            service["response_ms"] = local.get("response_ms")

            max_ms = local.get("max_ms")
            count = local.get("samples", 0)
            source = "korea"

            service["http_code"] = None

        elif service["status"] in (
            "operational", "degraded"
        ):
            count = 1

        service["measurement_source"] = source
        service["samples"] = count
        service["max_ms"] = max_ms
        service["pops"] = pops

        service["isolated_failure"] = bool(
            local.get("isolated_failure", False)
        )

        service["unlocated_failures"] = local.get(
            "unlocated_failures", 0
        )

        service["attempted"] = local.get(
            "attempted", 0
        )

        latest["services"][sid] = {
            "status": service["status"],
            "ms": service["response_ms"],
            "max_ms": max_ms,
            "source": source,
            "samples": count,
            "pops": pops
        }

    guidance = read(DATA / "guidance.json")

    guidance["display"] = build_display(
        status,
        guidance
    )

    write(DATA / "status.json", status)
    write(DATA / "history.json", history)
    write(DATA / "guidance.json", guidance)

    print("Public CDN metrics updated")


if __name__ == "__main__":
    main()