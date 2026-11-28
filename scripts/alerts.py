import os
import json
import xml.etree.ElementTree as ET

from regional_policy import evaluate
from pathlib import Path
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

DATA = Path("data")

STATUS = DATA / "status.json"
STATE = DATA / "alert_state.json"
EVENTS = DATA / "alerts.json"
GUIDANCE = DATA / "guidance.json"

RSS = Path("rss.xml")

SITE = "https://status.jwiki.kr"
PRIMARY = "https://jwiki.kr"
ALTERNATIVE = "https://alt.jwiki.kr"

KST = timezone(timedelta(hours=9))
NOW = datetime.now(timezone.utc)

REQUIRED_CHECKS = 2
MAX_GAP = timedelta(minutes=20)
RETENTION = timedelta(days=90)


def read_json(path, default):
    if not path.exists():
        return default

    return json.loads(
        path.read_text(encoding="utf-8")
    )


def write_json(path, data):
    temp = path.with_suffix(".tmp")

    temp.write_text(
        json.dumps(
            data,
            ensure_ascii=False,
            indent=2
        ),
        encoding="utf-8"
    )

    temp.replace(path)


def parse_time(value):
    try:
        return datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )
    except (AttributeError, ValueError, TypeError):
        return None


def normalize(value):
    if value in ("operational", "degraded"):
        return "up"

    if value == "down":
        return "down"

    return "unknown"


def update_route(record, observed):
    record = dict(record or {})

    if observed == record.get("candidate"):
        count = record.get("count", 0) + 1
    else:
        count = 1

    record["candidate"] = observed
    record["count"] = min(count, REQUIRED_CHECKS)

    if count >= REQUIRED_CHECKS:
        record["confirmed"] = observed

    record.setdefault("confirmed", "unknown")

    return record


def classify(primary, alternative):
    if primary == "up":
        return "normal"

    if primary == "down":
        if alternative == "up":
            return "failover"

        if alternative == "down":
            return "outage"

        return "primary_down"

    return "unknown"


MESSAGES = {
    "normal": {
        "title": "제이위키 정상 운영 중",
        "message": "기본 접속 주소를 정상적으로 이용하실 수 있습니다.",
        "url": PRIMARY
    },
    "slow_failover": {
        "title": "제이위키 기본 접속 주소 응답 지연",
        "message": (
            "현재 기본 접속 주소에서 응답 지연이 발생하고 있습니다.\n"
            "원활한 이용을 위해 대체 접속 주소를 이용해 주시기 바랍니다."
        ),
        "url": ALTERNATIVE
    },
    "failover": {
        "title": "제이위키 기본 접속 주소 장애",
        "message": (
            "현재 기본 접속 주소에서 일부 또는 전체 접속 장애가 발생하고 있습니다.\n"
            "정상화될 때까지 대체 접속 주소를 이용해 주시기 바랍니다."
        ),
        "url": ALTERNATIVE
    },
    "outage": {
        "title": "제이위키 접속 장애",
        "message": (
            "현재 기본 위키 주소와 대체 위키 주소 모두에서 "
            "접속 장애가 발생하고 있습니다."
        ),
        "url": None
    },
    "primary_down": {
        "title": "제이위키 기본 접속 주소 불안정",
        "message": (
            "현재 기본 접속 주소에서 문제가 발생하고 있습니다.\n"
            "대체 접속 주소도 정상 이용을 보장하기 어렵습니다."
        ),
        "url": None
    },
    "partial_alt": {
        "title": "제이위키 일부 서비스 불안정",
        "message": (
            "현재 기본 접속 주소에서 문제가 발생하고 있습니다.\n"
            "대체 주소의 위키 문서는 접속 가능하지만 "
            "일부 기능은 불안정할 수 있습니다."
        ),
        "url": ALTERNATIVE
    },
    "unknown": {
        "title": "현재 접속 상태 확인 중",
        "message": "최신 접속 상태를 확인하고 있습니다.",
        "url": None
    }
}

MESSAGES.update({
    "regional_slow": {
        "title": "제이위키 일부 CDN 경로 응답 지연",
        "message": (
            "일부 인터넷 회선에서 기본 접속 주소의 "
            "응답 지연이 확인되고 있습니다.\n"
            "이용이 불편한 경우 대체 접속 주소를 "
            "이용해 주시기 바랍니다."
        ),
        "url": ALTERNATIVE
    },
    "regional_down": {
        "title": "제이위키 일부 CDN 경로 접속 장애",
        "message": (
            "일부 인터넷 회선에서 기본 접속 주소의 "
            "접속 장애가 확인되고 있습니다.\n"
            "접속이 어려운 경우 대체 접속 주소를 "
            "이용해 주시기 바랍니다."
        ),
        "url": ALTERNATIVE
    }
})

MESSAGES.update({
    "regional_pending": {
        "title": "일부 CDN 경로 정상화 확인 중",
        "message": (
            "일부 접속 경로의 정상화 여부를 확인하고 있습니다.\n"
            "접속이 불편한 경우 대체 주소를 이용해 주시기 바랍니다."
        ),
        "url": ALTERNATIVE
    },
    "regional_pending_no_alt": {
        "title": "일부 CDN 경로 정상화 확인 중",
        "message": (
            "일부 접속 경로의 정상화 여부를 확인하고 있습니다."
        ),
        "url": None
    }
})

def create_event(mode, stamp):
    info = MESSAGES[mode].copy()

    if mode == "normal":
        info["title"] = "제이위키 정상화 안내"
        info["message"] = (
            "제이위키 기본 접속 주소의 "
            "장애가 해소되었습니다.\n"
            "기존 주소를 정상적으로 "
            "이용하실 수 있습니다."
        )

    return {
        "id": "jwiki-" + mode + "-" + stamp,
        "time": stamp,
        "type": mode,
        **info
    }


def generate_rss(events):
    root = ET.Element("rss", version="2.0")
    channel = ET.SubElement(root, "channel")

    ET.SubElement(channel, "title").text = (
        "제이위키 운영 알림"
    )

    ET.SubElement(channel, "link").text = SITE

    ET.SubElement(channel, "description").text = (
        "제이위키 접속 장애 및 정상화 안내"
    )

    ET.SubElement(channel, "language").text = "ko"

    ET.SubElement(channel, "ttl").text = "5"

    ET.SubElement(channel, "lastBuildDate").text = (
        format_datetime(NOW.astimezone(KST))
    )

    for event in reversed(events[-30:]):
        item = ET.SubElement(channel, "item")

        ET.SubElement(item, "title").text = (
            event["title"]
        )

        ET.SubElement(item, "link").text = (
            SITE + "/#" + event["id"]
        )

        ET.SubElement(
            item,
            "guid",
            isPermaLink="false"
        ).text = event["id"]

        description = event["message"]

        if event.get("url"):
            description += (
                "\n\n접속 주소: " + event["url"]
            )

        description += "\n\n운영 현황: " + SITE

        ET.SubElement(item, "description").text = (
            description
        )

        published = parse_time(event["time"])

        ET.SubElement(item, "pubDate").text = (
            format_datetime(
                published.astimezone(KST)
            )
        )

    ET.indent(root, space="  ")

    temp = RSS.with_suffix(".tmp")

    ET.ElementTree(root).write(
        temp,
        encoding="utf-8",
        xml_declaration=True
    )

    temp.replace(RSS)


def main():
    status = read_json(STATUS, {})
    state = read_json(STATE, {})
    events = read_json(EVENTS, [])

    stamp = status.get("updated_at")
    measured = parse_time(stamp)

    services = {
        s["id"]: s.get("status", "unknown")
        for s in status.get("services", [])
    }

    previous_time = parse_time(
        state.get("last_measurement")
    )

    fresh = (
        measured is not None
        and timedelta(0) <= NOW - measured <= MAX_GAP
    )

    new_sample = (
        fresh
        and (
            previous_time is None
            or measured > previous_time
        )
    )

    gap = (
        previous_time is not None
        and measured is not None
        and measured - previous_time > MAX_GAP
    )

    regional_path = Path(
        os.environ.get("RUNNER_TEMP", "/tmp")
    ) / "jwiki-regional.json"

    regional = read_json(regional_path, {})

    if fresh:
        mode = evaluate(
            services,
            regional,
            state,
            NOW,
            new_sample,
            gap
        )
    else:
        mode = "unknown"

    non_alert_modes = {
        "unknown",
        "regional_pending",
        "regional_pending_no_alt"
    }

    if new_sample:
        if gap:
            state["candidate_mode"] = None
            state["candidate_count"] = 0

        if mode == state.get("candidate_mode"):
            count = state.get("candidate_count", 0) + 1
        else:
            count = 1

        state["candidate_mode"] = mode

        state["candidate_count"] = min(
            count, REQUIRED_CHECKS
        )

        state["last_measurement"] = stamp

        if (
            count >= REQUIRED_CHECKS
            and mode not in non_alert_modes
        ):
            old_mode = state.get("announced_mode")

            should_notify = (
                mode != old_mode
                and not (
                    mode == "normal"
                    and old_mode is None
                )
            )

            if should_notify:
                events.append(
                    create_event(mode, stamp)
                )

                print(
                    "New public alert:", mode,
                    flush=True
                )

            state["announced_mode"] = mode

    state["mode"] = mode

    cutoff = NOW - RETENTION

    events = [
        e for e in events
        if parse_time(e.get("time"))
        and parse_time(e["time"]) >= cutoff
    ]

    guidance = {
        "updated_at": stamp,
        "mode": mode,
        **MESSAGES[mode]
    }

    write_json(STATE, state)
    write_json(EVENTS, events)
    write_json(GUIDANCE, guidance)

    generate_rss(events)

    print("Public guidance:", mode, flush=True)
    print("Public alerts:", len(events), flush=True)


if __name__ == "__main__":
    main()