import json
import re
import urllib.request

from pathlib import Path
from datetime import datetime, timedelta, timezone

DATA = Path("data")
DATA.mkdir(exist_ok=True)

NOW = datetime.now(timezone.utc)
STAMP = NOW.isoformat()

CF = "https://www.cloudflarestatus.com"
GC = "https://status.gcore.com"
VU = "https://status.vultr.com"

REGIONS = (
    r"seoul|incheon|busan|tokyo|osaka|hong kong"
    r"|\bICN\b|\bPUS\b|\bNRT\b|\bKIX\b|\bHKG\b"
)

NETWORK = (
    r"\bCDN\b|content delivery|network performance"
    r"|network connectivity"
)

providers = []
maintenance = []
incidents = []


def fetch(url):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "jWiki-Status-Monitor/2.0",
            "Accept": "application/json"
        }
    )

    with urllib.request.urlopen(req, timeout=20) as res:
        return json.loads(res.read())


def matches(text, pattern):
    return bool(re.search(pattern, str(text), re.I))


def parse_date(value):
    if not value:
        return None

    try:
        result = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )

        if result.tzinfo is None:
            result = result.replace(tzinfo=timezone.utc)

        return result

    except (ValueError, TypeError):
        return None


def normalize_status(value):
    key = re.sub(
        r"[^a-z]",
        "",
        str(value).lower()
    )

    return {
        "up": "operational",
        "ok": "operational",
        "operational": "operational",
        "none": "operational",
        "degradedperformance": "degraded",
        "degraded": "degraded",
        "partialoutage": "minor",
        "majoroutage": "major",
        "minor": "minor",
        "major": "major",
        "critical": "critical",
        "down": "down",
        "hasissues": "degraded",
        "undermaintenance": "under_maintenance",
        "oneundermaintenance": "under_maintenance",
        "someundermaintenance": "under_maintenance",
        "notstartedyet": "scheduled",
        "scheduled": "scheduled",
        "inprogress": "in_progress",
        "verifying": "monitoring",
        "investigating": "investigating",
        "identified": "identified",
        "monitoring": "monitoring",
        "ongoing": "investigating",
        "resolved": "resolved",
        "completed": "completed",
        "ended": "ended",
        "cancelled": "cancelled",
        "canceled": "cancelled"
    }.get(key, "unknown")


def maintenance_status(start, end, original):
    state = normalize_status(original)

    if state in {
        "completed", "resolved", "cancelled"
    }:
        return state

    begin = parse_date(start)
    finish = parse_date(end)

    if begin and NOW < begin:
        return "scheduled"

    if begin and NOW >= begin:
        if not finish or NOW < finish:
            return "in_progress"

    # 예정 종료 시간이 지났어도
    # 공식 종료 확인 전에는 완료로 단정하지 않는다.
    if state == "unknown":
        return "unknown"

    return state


def add_provider(name, status, description, url, components):
    providers.append({
        "name": name,
        "status": status,
        "description": description,
        "url": url,
        "components": components,
        "updated_at": STAMP
    })


def aggregate(components):
    states = [
        normalize_status(c.get("status"))
        for c in components
    ]

    if not states:
        return "unknown"

    for state in [
        "critical", "down", "major", "minor",
        "degraded", "under_maintenance", "unknown"
    ]:
        if state in states:
            return state

    return "operational"


def make_event(provider, raw, kind, base):
    updates = (
        raw.get("incident_updates")
        or raw.get("updates")
        or []
    )

    latest = raw.get("lastUpdate") or (
        updates[0] if updates else {}
    )

    if not isinstance(latest, dict):
        latest = {}

    start = (
        raw.get("scheduled_for")
        or raw.get("start")
        or raw.get("startedAt")
        or raw.get("created_at")
        or raw.get("createdAt")
    )

    end = (
        raw.get("scheduled_until")
        or raw.get("end")
        or raw.get("resolved_at")
    )

    if kind == "maintenance" and not end:
        begin = parse_date(start)
        duration = raw.get("duration")

        if begin and isinstance(duration, (int, float)):
            end = (
                begin + timedelta(minutes=duration)
            ).isoformat()

    state = normalize_status(raw.get("status"))

    if kind == "maintenance":
        state = maintenance_status(
            start, end, raw.get("status")
        )

    return {
        "id": provider + ":" + str(
            raw.get("id") or raw.get("name")
        ),
        "provider": provider,
        "type": kind,
        "title": raw.get("name") or raw.get("title") or "공식 공지",
        "status": state,
        "start": start,
        "end": end,
        "message": (
            latest.get("body")
            or latest.get("message")
            or raw.get("message")
            or raw.get("description")
            or ""
        ),
        "url": raw.get("shortlink") or raw.get("url") or base
    }


def cloudflare():
    data = fetch(CF + "/api/v2/summary.json")

    selected = [
        c for c in data["components"]
        if matches(c.get("name"), REGIONS)
        or matches(c.get("name"), NETWORK)
    ]

    components = [
        {
            "name": c["name"],
            "status": normalize_status(c.get("status"))
        }
        for c in selected
    ]

    add_provider(
        "Cloudflare",
        aggregate(components),
        "동아시아 노드 및 CDN 관련 공식 상태",
        CF,
        components
    )

    selected_ids = {
        c["id"] for c in selected
    }

    for key, target, kind in [
        ("incidents", incidents, "incident"),
        (
            "scheduled_maintenances",
            maintenance,
            "maintenance"
        )
    ]:
        for item in data.get(key, []):
            affected = item.get("components") or []

            relevant = (
                any(
                    c.get("id") in selected_ids
                    for c in affected
                )
                or matches(
                    item.get("name"),
                    REGIONS + "|" + NETWORK
                )
            )

            if relevant:
                target.append(
                    make_event(
                        "Cloudflare", item, kind, CF
                    )
                )


def gcore():
    data = fetch(GC + "/v3/summary.json")

    page = data["page"]

    add_provider(
        "Gcore",
        normalize_status(page.get("status")),
        "전체 공식 서비스 상태 · CDN 이외 제품 포함",
        GC,
        []
    )

    for key, target, kind in [
        ("activeIncidents", incidents, "incident"),
        ("activeMaintenances", maintenance, "maintenance"),
        ("scheduledMaintenances", maintenance, "maintenance")
    ]:
        for item in data.get(key, []):
            title = item.get("name") or item.get("title") or ""

            if matches(
                title,
                r"\bCDN\b|content delivery|multiple services"
            ):
                target.append(
                    make_event(
                        "Gcore", item, kind, GC
                    )
                )


def extract_vultr_date(message, label):
    found = re.search(
        label + r"\s*:\s*"
        r"(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})"
        r"\s*UTC",
        message,
        re.I
    )

    if not found:
        return None

    value = parse_date(found.group(1))

    return value.isoformat() if value else None


def vultr():
    data = fetch(VU + "/status.json")

    tokyo = data["regions"]["nrt"]

    regional = tokyo["alerts"]
    global_alerts = data.get("service_alerts", [])

    components = []

    for alerts, scope in [
        (regional, "Tokyo"),
        (global_alerts, "공통 서비스")
    ]:
        events = {}

        for item in alerts:
            title = item.get("subject") or "Vultr 공식 공지"

            entries = item.get("entries") or []

            entries = sorted(
                entries,
                key=lambda e: e.get("updated_at") or "",
                reverse=True
            )

            message = (
                entries[0].get("message", "")
                if entries else ""
            )

            full_message = "\n".join(
                e.get("message", "") for e in entries
            )

            start = extract_vultr_date(
                full_message, "Start Time"
            )

            end = extract_vultr_date(
                full_message, "End Time"
            )

            is_maintenance = matches(
                title + "\n" + full_message,
                r"maintenance|scheduled upgrade"
            )

            kind = (
                "maintenance"
                if is_maintenance
                else "incident"
            )

            state = normalize_status(item.get("status"))

            if is_maintenance:
                state = maintenance_status(
                    start, end, item.get("status")
                )

            event = {
                "id": "Vultr Tokyo:" + str(
                    item.get("id") or title
                ),
                "provider": "Vultr Tokyo",
                "type": kind,
                "title": "[" + scope + "] " + title,
                "status": state,
                "start": start or item.get("start_date"),
                "end": end,
                "message": message,
                "url": VU
            }

            events[event["id"]] = event

        active_states = []

        for event in events.values():
            if event["type"] == "maintenance":
                maintenance.append(event)

                if event["status"] == "in_progress":
                    active_states.append("under_maintenance")

            else:
                incidents.append(event)

                if event["status"] not in {
                    "resolved", "completed", "cancelled"
                }:
                    active_states.append("degraded")

        components.append({
            "name": scope,
            "status": (
                "degraded"
                if "degraded" in active_states
                else "under_maintenance"
                if active_states
                else "operational"
            )
        })

    add_provider(
        "Vultr Tokyo",
        aggregate(components),
        "도쿄 리전 및 공통 서비스 공식 공지 기준",
        VU,
        components
    )


def deduplicate(items):
    return list({
        item["id"]: item
        for item in items
    }.values())


path = DATA / "providers.json"

old = (
    json.loads(path.read_text(encoding="utf-8"))
    if path.exists()
    else {}
)

for name, url, func in [
    ("Cloudflare", CF, cloudflare),
    ("Gcore", GC, gcore),
    ("Vultr Tokyo", VU, vultr)
]:
    try:
        func()
        print(name, "OK", flush=True)

    except Exception as exc:
        providers[:] = [
            p for p in providers if p["name"] != name
        ]

        maintenance[:] = [
            e for e in maintenance if e["provider"] != name
        ]

        incidents[:] = [
            e for e in incidents if e["provider"] != name
        ]

        previous = next(
            (
                p for p in old.get("providers", [])
                if p["name"] == name
            ),
            {}
        )

        providers.append({
            **previous,
            "name": name,
            "status": "unknown",
            "description": "공식 상태 정보 수집 실패",
            "url": url,
            "fetch_error": True
        })

        for key, target in [
            ("maintenance", maintenance),
            ("incidents", incidents)
        ]:
            target.extend([
                {**e, "stale": True}
                for e in old.get(key, [])
                if e["provider"] == name
            ])

        print(
            name, "ERROR", type(exc).__name__, str(exc),
            flush=True
        )

archive = old.get("archive", [])

successful = {
    p["name"] for p in providers
    if not p.get("fetch_error")
}

current = {
    e["id"] for e in maintenance + incidents
}

finished = {
    "resolved", "completed", "cancelled", "ended"
}

for event in old.get("maintenance", []) + old.get("incidents", []):
    if (
        event["id"] not in current
        and event["provider"] in successful
    ):
        archive.append({
            **event,
            "status": "ended",
            "stale": False,
            "archived_at": STAMP
        })

for target in [maintenance, incidents]:
    for event in target[:]:
        if event["status"] in finished:
            archive.append({
                **event,
                "archived_at": STAMP
            })

            target.remove(event)

active_ids = {
    e["id"] for e in maintenance + incidents
}

cutoff = NOW - timedelta(days=90)

archive = [
    e for e in archive
    if e["id"] not in active_ids
    and parse_date(e.get("archived_at"))
    and parse_date(e["archived_at"]) >= cutoff
]

result = {
    "updated_at": STAMP,
    "providers": providers,
    "maintenance": deduplicate(maintenance),
    "incidents": deduplicate(incidents),
    "archive": deduplicate(archive)
}

temp = path.with_suffix(".tmp")

temp.write_text(
    json.dumps(result, ensure_ascii=False, indent=2),
    encoding="utf-8"
)

temp.replace(path)

print(
    "Providers:", len(providers),
    "Maintenance:", len(result["maintenance"]),
    "Incidents:", len(result["incidents"]),
    "Archive:", len(result["archive"]),
    flush=True
)