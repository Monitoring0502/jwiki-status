import os
import json
import subprocess
from pathlib import Path
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit, urlunsplit, quote

DATA = Path("data")
DATA.mkdir(exist_ok=True)

NOW = datetime.now(timezone.utc)
STAMP = NOW.isoformat()

SERVICES = [
    {
        "id": "cloudflare",
        "name": "위키 문서 (Cloudflare)",
        "url": "https://jwiki.kr/wiki/index.php",
        "cdn": "cloudflare",
        "category": "wiki"
    },
    {
        "id": "gcore",
        "name": "위키 문서 (Gcore)",
        "url": "https://alt.jwiki.kr/wiki/index.php",
        "cdn": "gcore",
        "category": "wiki"
    },
    {
        "id": "mediawiki",
        "name": "MediaWiki API (Cloudflare)",
        "url": "https://jwiki.kr/wiki/api.php?action=query&meta=siteinfo&format=json",
        "cdn": "cloudflare",
        "category": "api"
    },
    {
        "id": "mediawiki_gcore",
        "name": "MediaWiki API (Gcore)",
        "url": "https://alt.jwiki.kr/wiki/api.php?action=query&meta=siteinfo&format=json",
        "cdn": "gcore",
        "category": "api"
    },
    {
        "id": "rhymix",
        "name": "저스트보드 (Cloudflare)",
        "url": "https://jwiki.kr/rhymix/",
        "cdn": "cloudflare",
        "category": "community"
    },
    {
        "id": "rhymix_gcore",
        "name": "저스트보드 (Gcore)",
        "url": "https://alt.jwiki.kr/rhymix/",
        "cdn": "gcore",
        "category": "community"
    },
    {
        "id": "static_cf",
        "name": "정적 이미지 (Cloudflare)",
        "url": "https://jwiki.kr/wiki/images/3/37/한국어방언_지도.png",
        "cdn": "cloudflare",
        "category": "static"
    },
    {
        "id": "static_gc",
        "name": "정적 이미지 (Gcore)",
        "url": "https://alt.jwiki.kr/wiki/images/3/37/한국어방언_지도.png",
        "cdn": "gcore",
        "category": "static"
    }
]

PUBLIC_IDS = {
    "cloudflare",
    "gcore",
    "rhymix",
    "rhymix_gcore"
}

SERVICES = [
    s for s in SERVICES
    if s["id"] in PUBLIC_IDS
]


def read_json(path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8"
    )
    temp.replace(path)

def encode_url(url):
    parts = urlsplit(url)

    return urlunsplit((
        parts.scheme,
        parts.netloc,
        quote(parts.path, safe="/%:"),
        parts.query,
        parts.fragment
    ))

def check(service):
    result = {
        **service,
        "checked_at": STAMP,
        "status": "unknown",
        "http_code": None,
        "response_ms": None
    }

    fmt = "%{json}"

    command = [
        "curl",
        "--silent",
        "--show-error",
        "--connect-timeout", "10",
        "--max-time", "15",
        "--user-agent", "jWiki-Status-Monitor/1.0",
        "--header",
        "X-JWiki-Monitor-Token: " + os.environ["MONITOR_TOKEN"],
        "--output", "/dev/null",
        "--write-out",
        fmt + "\n%header{cf-cache-status}\n%header{cache}\n%header{x-cache}\n%header{cf-ray}",
        encode_url(service["url"])
    ]

    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=20
        )

        lines = proc.stdout.split("\n")
        info = json.loads(lines[0])

        code = int(info.get("http_code", 0))
        dns = float(info.get("time_namelookup", 0))
        connect = float(info.get("time_connect", 0))
        tls = float(info.get("time_appconnect", 0))
        ttfb = float(info.get("time_starttransfer", 0))
        total = float(info.get("time_total", 0))

        cf_cache = lines[1].strip() if len(lines) > 1 else ""
        gc_cache = lines[2].strip() if len(lines) > 2 else ""
        x_cache = lines[3].strip() if len(lines) > 3 else ""
        cf_ray = lines[4].strip() if len(lines) > 4 else ""

        result.update({
            "http_code": code,
            "response_ms": round(total * 1000),
            "dns_ms": round(dns * 1000),
            "tcp_ms": round(max(0, connect - dns) * 1000),
            "tls_ms": round(max(0, tls - connect) * 1000),
            "ttfb_ms": round(ttfb * 1000),
            "wait_ms": round(max(0, ttfb - tls) * 1000),
            "download_ms": round(max(0, total - ttfb) * 1000),
            "cache_status": cf_cache or gc_cache or x_cache or None,
            "edge": cf_ray.rsplit("-", 1)[-1] if cf_ray else None,
            "http_version": info.get("http_version"),
            "size_bytes": info.get("size_download")
        })

        if code in (401, 403, 429):
            result["status"] = "unknown"
        elif proc.returncode != 0 or not 200 <= code < 300:
            result["status"] = "down"
        elif total >= 1.5:
            result["status"] = "degraded"
        else:
            result["status"] = "operational"

    except (subprocess.TimeoutExpired, ValueError, OSError):
        result["status"] = "unknown"

    return result


def main():
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(check, SERVICES))

    public_fields = {
        "id",
        "name",
        "url",
        "cdn",
        "category",
        "checked_at",
        "status",
        "http_code",
        "response_ms"
    }

    results = [
        {
            k: v for k, v in item.items()
            if k in public_fields
        }
        for item in results
    ]

    history = read_json(DATA / "history.json", [])

    cutoff = NOW - timedelta(days=90)

    history = [
        item for item in history
        if datetime.fromisoformat(item["time"]) >= cutoff
    ]

    for row in history:
        row["services"] = {
            sid: {
                k: v for k, v in service.items()
                if k in {
                    "status",
                    "ms",
                    "source",
                    "max_ms",
                    "samples",
                    "pops"
                }
            }
            for sid, service in row.get("services", {}).items()
            if sid in PUBLIC_IDS
        }

    history.append({
        "time": STAMP,
        "services": {
            item["id"]: {
                "status": item["status"],
                "ms": item["response_ms"]
            }
            for item in results
        }
    })

    write_json(DATA / "history.json", history)

    for result in results:
        print(
            result["name"],
            result["status"],
            result["http_code"],
            result["response_ms"]
        )

    write_json(DATA / "status.json", {
        "updated_at": STAMP,
        "services": results,
        "probe": "GitHub Actions"
    })


if __name__ == "__main__":
    main()