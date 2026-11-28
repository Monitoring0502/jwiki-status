import os
import re
import json
import urllib.request
import urllib.error

from pathlib import Path
from datetime import datetime, timezone, timedelta

WEBHOOK = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
MESSAGE_ID = os.environ.get("DISCORD_MESSAGE_ID", "").strip()
INITIALIZE = os.environ.get("DISCORD_INITIALIZE") == "1"

DATA = Path("data")
KST = timezone(timedelta(hours=9))

PRIMARY = "https://jwiki.kr"
ALTERNATIVE = "https://alt.jwiki.kr"
STATUS_PAGE = "https://status.jwiki.kr"

COLORS = {
    "normal": 0x23A559,
    "warning": 0xF0B232,
    "down": 0xED4245,
    "unknown": 0x949BA4
}

MODES = {
    "normal": (
        "normal",
        "제이위키 정상 운영 중",
        "기본 접속 주소를 정상적으로 이용하실 수 있습니다.",
        PRIMARY
    ),
    "slow_failover": (
        "warning",
        "기본 접속 주소 응답 지연",
        "원활한 이용을 위해 대체 접속 주소를 이용해 주시기 바랍니다.",
        ALTERNATIVE
    ),
    "failover": (
        "warning",
        "기본 접속 주소 장애",
        "정상화될 때까지 대체 접속 주소를 이용해 주시기 바랍니다.",
        ALTERNATIVE
    ),
    "regional_slow": (
        "warning",
        "일부 CDN 경로 응답 지연",
        "기본 주소 이용이 불편한 경우 대체 접속 주소를 이용해 주시기 바랍니다.",
        ALTERNATIVE
    ),
    "regional_down": (
        "warning",
        "일부 CDN 경로 접속 장애",
        "기본 주소에 접속하기 어려운 경우 대체 접속 주소를 이용해 주시기 바랍니다.",
        ALTERNATIVE
    ),
    "partial_alt": (
        "warning",
        "일부 서비스 불안정",
        "대체 주소를 이용할 수 있지만 일부 기능은 불안정할 수 있습니다.",
        ALTERNATIVE
    ),
    "primary_down": (
        "warning",
        "제이위키 접속 불안정",
        "기본 주소에서 문제가 발생하고 있습니다. 대체 주소의 상태도 확인하고 있습니다.",
        None
    ),
    "regional_pending": (
        "warning",
        "일부 CDN 경로 정상화 확인 중",
        "일부 접속 경로의 정상화 여부를 확인하고 있습니다. 접속이 불편한 경우 대체 주소를 이용해 주시기 바랍니다.",
        ALTERNATIVE
    ),
    "regional_pending_no_alt": (
        "warning",
        "일부 CDN 경로 정상화 확인 중",
        "일부 접속 경로의 정상화 여부를 확인하고 있습니다.",
        None
    ),
    "outage": (
        "down",
        "제이위키 접속 장애",
        "현재 기본 위키 주소와 대체 위키 주소 모두 접속이 어렵습니다.",
        None
    ),
    "unknown": (
        "unknown",
        "서비스 상태 확인 중",
        "최신 접속 상태를 확인하고 있습니다.",
        None
    )
}

LABELS = {
    "operational": "정상",
    "degraded": "불안정",
    "down": "장애",
    "unknown": "미확인"
}


def read_json(name):
    try:
        return json.loads(
            (DATA / name).read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return {}


def parse_time(value):
    try:
        dt = datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )

        if dt.tzinfo is None:
            return None

        return dt

    except (AttributeError, TypeError, ValueError):
        return None


def fresh(dt):
    if dt is None:
        return False

    age = datetime.now(timezone.utc) - dt

    return timedelta(0) <= age <= timedelta(minutes=20)


def route_status(services, ids):
    states = [
        services.get(sid, "unknown")
        for sid in ids
    ]

    if all(s == "down" for s in states):
        return "장애"

    if "down" in states or "degraded" in states:
        return "불안정"

    if "unknown" in states:
        return "미확인"

    if all(s == "operational" for s in states):
        return "정상"

    return "미확인"


def make_button(label, url):
    return {
        "type": 2,
        "style": 5,
        "label": label,
        "url": url
    }


def build_payload():
    guidance = read_json("guidance.json")
    status = read_json("status.json")

    measured = parse_time(
        status.get("updated_at")
    )

    guidance_time = parse_time(
        guidance.get("updated_at")
    )

    valid = (
        fresh(measured)
        and fresh(guidance_time)
        and measured == guidance_time
    )

    fallback = {
        "color": "unknown",
        "title": "서비스 상태 확인 중",
        "message": "최신 접속 상태를 확인하고 있습니다.",
        "url": None,
        "primary_status": "미확인",
        "alternative_status": "미확인"
    }

    info = (
        guidance.get("display") or fallback
        if valid else fallback
    )

    color = {
        "normal": "normal",
        "partial": "warning",
        "failover": "warning",
        "outage": "down",
        "unknown": "unknown"
    }.get(info.get("color"), "unknown")

    title = info.get("title", fallback["title"])

    description = info.get(
        "message",
        fallback["message"]
    )

    url = info.get("url")

    if url not in (PRIMARY, ALTERNATIVE):
        url = None

    primary_status = info.get(
        "primary_status",
        "미확인"
    )

    alternative_status = info.get(
        "alternative_status",
        "미확인"
    )

    if measured:
        stamp = measured.astimezone(KST).strftime(
            "%Y.%m.%d. %H:%M:%S"
        )
    else:
        stamp = "미확인"

    embed = {
        "title": title,
        "description": description,
        "color": COLORS[color],
        "fields": [
            {
                "name": "기본 접속 주소",
                "value": (
                    "[jwiki.kr](https://jwiki.kr)\n"
                    + primary_status
                ),
                "inline": True
            },
            {
                "name": "대체 접속 주소",
                "value": (
                    "[alt.jwiki.kr](https://alt.jwiki.kr)\n"
                    + alternative_status
                ),
                "inline": True
            },
            {
                "name": "마지막 측정",
                "value": stamp + " (KST)",
                "inline": False
            }
        ],
        "footer": {
            "text": "제이위키 서비스 상태 · 5분 간격 갱신"
        }
    }

    buttons = []

    if url == PRIMARY:
        buttons.append(
            make_button("기본 주소로 접속", PRIMARY)
        )

    elif url == ALTERNATIVE:
        buttons.append(
            make_button("대체 주소로 접속", ALTERNATIVE)
        )

    buttons.append(
        make_button("서비스 상태", STATUS_PAGE)
    )

    return {
        "content": "",
        "embeds": [embed],
        "allowed_mentions": {
            "parse": []
        },
        "components": [
            {
                "type": 1,
                "components": buttons
            }
        ]
    }


def request(url, method, payload):
    req = urllib.request.Request(
        url,
        data=json.dumps(
            payload,
            ensure_ascii=False
        ).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "User-Agent": "jWiki-Status-Monitor/1.0"
        },
        method=method
    )

    try:
        with urllib.request.urlopen(
            req, timeout=20
        ) as response:

            raw = response.read()

            return json.loads(raw) if raw else {}

    except urllib.error.HTTPError as error:
        raise SystemExit(
            f"Discord API HTTP {error.code}"
        ) from None

    except Exception:
        raise SystemExit(
            "Discord request failed"
        ) from None


def main():
    if not WEBHOOK:
        raise SystemExit(
            "DISCORD_WEBHOOK_URL missing"
        )

    if not re.fullmatch(
        r"https://discord\.com/api/(?:v\d+/)?webhooks/"
        r"\d+/[A-Za-z0-9._-]+/?",
        WEBHOOK
    ):
        raise SystemExit(
            "Invalid Discord webhook URL"
        )

    webhook = WEBHOOK.rstrip("/")

    payload = build_payload()

    if INITIALIZE:
        if MESSAGE_ID:
            raise SystemExit(
                "Message already configured"
            )

        result = request(
            webhook + "?wait=true&with_components=true",
            "POST",
            payload
        )

        message_id = result.get("id")

        if not message_id:
            raise SystemExit(
                "Discord message ID unavailable"
            )

        print(
            "DISCORD_MESSAGE_ID=" + str(message_id),
            flush=True
        )

        return

    if not MESSAGE_ID:
        print(
            "Discord message ID not configured; skipping update"
        )
        return

    if not MESSAGE_ID.isdigit():
        raise SystemExit(
            "Invalid Discord message ID"
        )

    request(
        webhook
        + "/messages/"
        + MESSAGE_ID
        + "?with_components=true",
        "PATCH",
        payload
    )

    print(
        "Discord status message updated",
        flush=True
    )


if __name__ == "__main__":
    main()