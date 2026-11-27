import json
import re
import urllib.request
from pathlib import Path
from datetime import datetime, timedelta, timezone

DATA = Path("data")
DATA.mkdir(exist_ok=True)

NOW = datetime.now(timezone.utc).isoformat()

CF_URL = "https://www.cloudflarestatus.com"
GC_URL = "https://status.gcore.com"
VU_URL = "https://status.vultr.com"

providers = []
maintenance = []
incidents = []


def fetch(url):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "jWiki-Status-Monitor/1.0",
            "Accept": "application/json"
        }
    )

    with urllib.request.urlopen(req, timeout=20) as response:
        return json.loads(response.read())


def relevant(text, pattern):
    return bool(re.search(pattern, text, re.I))


def make_event(provider, raw, kind, base):
    updates = raw.get("incident_updates") or raw.get("updates") or []
    latest = updates[0] if updates else {}

    if not isinstance(latest, dict):
        latest = {}

    return {
        "id": provider + ":" + str(
            raw.get("id") or raw.get("name") or raw.get("title")
        ),
        "provider": provider,
        "type": kind,
        "title": raw.get("name") or raw.get("title") or "공식 공지",
        "status": str(raw.get("status", "unknown")).lower(),
        "start": (
            raw.get("scheduled_for")
            or raw.get("start")
            or raw.get("startedAt")
            or raw.get("startDate")
            or raw.get("created_at")
            or raw.get("createdAt")
        ),
        "end": (
            raw.get("scheduled_until")
            or raw.get("end")
            or raw.get("endDate")
            or raw.get("resolved_at")
        ),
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
    data = fetch(CF_URL + "/api/v2/summary.json")

    pattern = (
        r"seoul|incheon|busan|tokyo|osaka|hong kong"
        r"|\bICN\b|\bNRT\b|\bKIX\b|\bHKG\b"
        r"|global|cdn|network"
    )

    selected = [
        c for c in data.get("components", [])
        if relevant(c.get("name", ""), pattern)
    ]

    providers.append({
        "name": "Cloudflare",
        "status": data.get("status", {}).get("indicator", "unknown"),
        "description": data.get("status", {}).get("description", ""),
        "url": CF_URL,
        "components": [
            {
                "name": c.get("name"),
                "status": c.get("status")
            }
            for c in selected
        ],
        "updated_at": NOW
    })

    selected_ids = {c.get("id") for c in selected}

    for key, target, kind in [
        ("incidents", incidents, "incident"),
        ("scheduled_maintenances", maintenance, "maintenance")
    ]:
        for item in data.get(key, []):
            components = item.get("components", [])

            if (
                relevant(item.get("name", ""), pattern)
                or any(c.get("id") in selected_ids for c in components)
                or not components
            ):
                target.append(
                    make_event("Cloudflare", item, kind, CF_URL)
                )


def gcore():
    data = fetch(GC_URL + "/v3/summary.json")

    page = data.get("page") or {}

    providers.append({
        "name": "Gcore",
        "status": str(
            page.get("status") or data.get("status") or "unknown"
        ).lower(),
        "description": "공식 전체 서비스 상태",
        "url": GC_URL,
        "updated_at": NOW
    })

    pattern = r"cdn|content delivery|global|network|seoul|tokyo|hong kong"

    for key, target, kind in [
        ("activeIncidents", incidents, "incident"),
        ("activeMaintenances", maintenance, "maintenance"),
        ("scheduledMaintenances", maintenance, "maintenance")
    ]:
        for item in data.get(key, []):
            title = item.get("name") or item.get("title") or ""

            if relevant(title, pattern):
                target.append(
                    make_event("Gcore", item, kind, GC_URL)
                )


def vultr():
    data = fetch(VU_URL + "/status.json")

    found = []

    def walk(obj, inherited_tokyo=False):
        if isinstance(obj, list):
            for child in obj:
                walk(child, inherited_tokyo)

        elif isinstance(obj, dict):
            location = str(
                obj.get("location")
                or obj.get("location_name")
                or obj.get("region")
                or ""
            )

            tokyo = inherited_tokyo or relevant(
                location, r"tokyo|\bnrt\b"
            )

            if tokyo:
                found.append(obj)

            for key, value in obj.items():
                if isinstance(value, (dict, list)):
                    walk(
                        value,
                        tokyo or relevant(str(key), r"tokyo|\bnrt\b")
                    )

    walk(data)

    providers.append({
        "name": "Vultr Tokyo",
        "status": "unknown",
        "description": (
            "도쿄 리전 공식 공지 확인"
            if found else
            "도쿄 리전 데이터 미확인"
        ),
        "url": VU_URL,
        "updated_at": NOW
    })

    for item in found:
        title = item.get("title") or item.get("name")
        message = item.get("message")

        if not title and not message:
            continue

        if not title:
            item = {**item, "title": str(message).splitlines()[0]}

        text = str(title) + " " + str(message)

        is_maintenance = relevant(
            text, r"maintenance|upgrade|scheduled"
        )

        target = maintenance if is_maintenance else incidents
        kind = "maintenance" if is_maintenance else "incident"

        target.append(
            make_event("Vultr Tokyo", item, kind, VU_URL)
        )


def deduplicate(items):
    return list({
        item["id"]: item for item in items
    }.values())


for name, url, func in [
    ("Cloudflare", CF_URL, cloudflare),
    ("Gcore", GC_URL, gcore),
    ("Vultr Tokyo", VU_URL, vultr)
]:
    try:
        func()
        print(name, "OK")

    except Exception as exc:
        providers[:] = [
            p for p in providers if p["name"] != name
        ]

        providers.append({
            "name": name,
            "status": "unknown",
            "description": "공식 상태 정보 수집 실패",
            "url": url
        })

        print(name, "ERROR", str(exc))


path = DATA / "providers.json"

old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
archive = old.get("archive", [])

current_ids = {
    item["id"] for item in maintenance + incidents
}

successful = {
    p["name"] for p in providers
    if p.get("updated_at")
}

for item in old.get("maintenance", []) + old.get("incidents", []):
    if (
        item["id"] not in current_ids
        and item["provider"] in successful
        and not item["provider"].startswith("Vultr")
    ):
        archive.append({
            **item,
            "status": "ended",
            "archived_at": NOW
        })

cutoff = datetime.now(timezone.utc) - timedelta(days=90)

archive = [
    item for item in archive
    if datetime.fromisoformat(item["archived_at"]) >= cutoff
]

result = {
    "updated_at": NOW,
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