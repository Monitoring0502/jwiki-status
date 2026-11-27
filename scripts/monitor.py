import os
import json
import subprocess
from pathlib import Path
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor

DATA = Path("data")
DATA.mkdir(exist_ok=True)

NOW = datetime.now(timezone.utc)
STAMP = NOW.isoformat()

SERVICES = [
    {
        "id": "cloudflare",
        "name": "제이위키 (Cloudflare)",
        "url": "https://jwiki.kr/wiki/index.php"
    },
    {
        "id": "gcore",
        "name": "제이위키 (Gcore)",
        "url": "https://alt.jwiki.kr/wiki/index.php"
    },
    {
        "id": "mediawiki",
        "name": "MediaWiki API",
        "url": "https://jwiki.kr/wiki/api.php?action=query&meta=siteinfo&format=json"
    },
    {
        "id": "rhymix",
        "name": "제이위키 커뮤니티",
        "url": "https://jwiki.kr/rhymix/"
    }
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


def check(service):
    result = {
        **service,
        "checked_at": STAMP,
        "status": "unknown",
        "http_code": None,
        "response_ms": None
    }

    fmt = (
        "%{http_code} %{time_namelookup} "
        "%{time_connect} %{time_appconnect} "
        "%{time_starttransfer} %{time_total}"
    )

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
        "--write-out", fmt,
        service["url"]
    ]

    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=20
        )

        parts = proc.stdout.strip().split()

        if len(parts) != 6:
            result["status"] = "down"
            return result

        code = int(parts[0])
        dns, connect, tls, ttfb, total = map(float, parts[1:])

        result.update({
            "http_code": code,
            "response_ms": round(total * 1000),
            "dns_ms": round(dns * 1000),
            "tcp_ms": round(max(0, connect - dns) * 1000),
            "tls_ms": round(max(0, tls - connect) * 1000),
            "ttfb_ms": round(ttfb * 1000)
        })

        if code in (401, 403, 429):
            result["status"] = "unknown"
        elif proc.returncode != 0 or not 200 <= code < 300:
            result["status"] = "down"
        elif total >= 2:
            result["status"] = "degraded"
        else:
            result["status"] = "operational"

    except (subprocess.TimeoutExpired, ValueError, OSError):
        result["status"] = "unknown"

    return result


def main():
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(check, SERVICES))

    history = read_json(DATA / "history.json", [])

    cutoff = NOW - timedelta(days=90)

    history = [
        item for item in history
        if datetime.fromisoformat(item["time"]) >= cutoff
    ]

    history.append({
        "time": STAMP,
        "services": {
            item["id"]: {
                "status": item["status"],
                "ms": item["response_ms"],
                "code": item["http_code"]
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