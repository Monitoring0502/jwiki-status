import json

from pathlib import Path
from datetime import datetime, timezone, timedelta

DATA = Path("data")
NOW = datetime.now(timezone.utc)


def read(name):
    return json.loads(
        (DATA / name).read_text(encoding="utf-8")
    )


def write(name, data):
    path = DATA / name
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


def parse_time(value):
    try:
        dt = datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )

        if dt.tzinfo is None:
            return None

        return dt

    except (ValueError, TypeError, AttributeError):
        return None


def clean_history():
    history = read("history.json")

    cutoff_90 = NOW - timedelta(days=90)
    cutoff_30 = NOW - timedelta(days=30)
    cutoff_1 = NOW - timedelta(hours=24)

    cleaned = []

    for row in history:
        stamp = parse_time(row.get("time"))

        if stamp is None or stamp < cutoff_90:
            continue

        services = {}

        for sid, value in row.get("services", {}).items():
            item = {
                "status": value.get("status", "unknown")
            }

            # 30일 이내에는 응답 시간 정보 유지
            if stamp >= cutoff_30:
                for key in (
                    "ms", "source",
                    "max_ms", "samples"
                ):
                    if key in value:
                        item[key] = value[key]

            # CDN 거점별 상세 기록은 24시간만 유지
            if stamp >= cutoff_1:
                if "pops" in value:
                    item["pops"] = value["pops"]

            services[sid] = item

        cleaned.append({
            "time": row["time"],
            "services": services
        })

    cleaned.sort(key=lambda row: row["time"])

    write("history.json", cleaned)

    print(
        "Monitoring history retained:",
        len(cleaned),
        flush=True
    )


def clean_providers():
    data = read("providers.json")

    # 종료된 공식 장애 및 점검 이력 제거
    data["archive"] = []

    finished = {
        "resolved",
        "completed",
        "ended",
        "cancelled",
        "canceled"
    }

    for key in ("maintenance", "incidents"):
        data[key] = [
            item
            for item in data.get(key, [])
            if item.get("status") not in finished
        ]

    write("providers.json", data)

    print("Provider history cleaned", flush=True)


def main():
    clean_history()
    clean_providers()


if __name__ == "__main__":
    main()