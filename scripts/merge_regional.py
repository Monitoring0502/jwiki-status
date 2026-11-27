import os
import json

from pathlib import Path
from datetime import datetime, timezone, timedelta

DATA = Path("data")

REGIONAL = Path(
    os.environ.get("RUNNER_TEMP", "/tmp")
) / "jwiki-regional.json"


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


def main():
    status = read(DATA / "status.json")
    history = read(DATA / "history.json")

    regional = read(REGIONAL) if REGIONAL.exists() else {}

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

    stamp = status.get("updated_at")

    latest = next(
        (
            row for row in reversed(history)
            if row["time"] == stamp
        ),
        None
    )

    for service in status.get("services", []):
        sid = service["id"]
        regional_service = metrics.get(sid, {})

        source = "github"
        count = 1

        max_ms = service.get("response_ms")

        if regional_service.get("status") in (
            "operational", "degraded", "down"
        ):
            service["status"] = regional_service["status"]

            service["response_ms"] = (
                regional_service.get("response_ms")
            )

            max_ms = regional_service.get("max_ms")
            count = regional_service.get("samples", 0)
            source = "korea"

            # 복수 노드 측정에서는 단일 HTTP 코드를
            # 대표값으로 표시하지 않는다.
            service["http_code"] = None

        service["measurement_source"] = source
        service["samples"] = count
        service["max_ms"] = max_ms

        if latest is not None:
            latest["services"][sid] = {
                "status": service["status"],
                "ms": service["response_ms"],
                "max_ms": max_ms,
                "source": source,
                "samples": count
            }

    write(DATA / "status.json", status)
    write(DATA / "history.json", history)

    print("Public response metrics updated")


if __name__ == "__main__":
    main()