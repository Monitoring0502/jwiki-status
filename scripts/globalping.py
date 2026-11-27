import os
import json
import time
import urllib.request
import urllib.error

from concurrent.futures import ThreadPoolExecutor

API = "https://api.globalping.io/v1"
TOKEN = os.environ.get("GLOBALPING_TOKEN", "").strip()

SLOW_MS = 2500
POLL_TIMEOUT = 45

LOCATIONS = [
    {
        "magic": "South Korea+eyeball-network",
        "limit": 3
    },
    {
        "magic": "Tokyo+eyeball-network",
        "limit": 1
    },
    {
        "magic": "Hong Kong+eyeball-network",
        "limit": 1
    }
]

TARGETS = [
    {
        "id": "cloudflare",
        "host": "jwiki.kr",
        "path": "/wiki/index.php"
    },
    {
        "id": "gcore",
        "host": "alt.jwiki.kr",
        "path": "/wiki/index.php"
    },
    {
        "id": "rhymix",
        "host": "jwiki.kr",
        "path": "/rhymix/"
    },
    {
        "id": "rhymix_gcore",
        "host": "alt.jwiki.kr",
        "path": "/rhymix/"
    }
]


def request(path, payload=None):
    headers = {
        "Accept": "application/json",
        "User-Agent": "jWiki-Status-Monitor/1.0"
    }

    if TOKEN:
        headers["Authorization"] = "Bearer " + TOKEN

    data = None

    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(
        API + path,
        data=data,
        headers=headers,
        method="POST" if data is not None else "GET"
    )

    with urllib.request.urlopen(req, timeout=15) as response:
        return json.loads(response.read())


def start_measurement(target, locations):
    payload = {
        "type": "http",
        "target": target["host"],
        "locations": locations,
        "measurementOptions": {
            "protocol": "HTTPS",
            "request": {
                "method": "GET",
                "path": target["path"]
            }
        }
    }

    result = request("/measurements", payload)

    return result["id"]


def wait_measurement(measurement_id):
    deadline = time.monotonic() + POLL_TIMEOUT

    time.sleep(2)

    while time.monotonic() < deadline:
        result = request(
            "/measurements/" + measurement_id
        )

        if result.get("status") != "in-progress":
            return result

        time.sleep(2)

    raise TimeoutError("Globalping measurement timeout")


def classify(result):
    code = result.get("statusCode")
    ms = (result.get("timings") or {}).get("total")

    if result.get("status") != "finished":
        if (
            result.get("status") == "failed"
            and result.get("failureSource") == "target"
        ):
            return "down", code, ms

        return "unknown", code, ms

    if not isinstance(code, int):
        return "unknown", code, ms

    if code in (401, 403, 429):
        return "unknown", code, ms

    if 200 <= code < 300:
        if not isinstance(ms, (int, float)):
            return "unknown", code, ms

        return (
            "degraded" if ms >= SLOW_MS
            else "operational"
        ), code, ms

    if code >= 500:
        return "down", code, ms

    return "unknown", code, ms


def summarize(target, measurement):
    rows = []

    for entry in measurement.get("results", []):
        probe = entry.get("probe") or {}
        result = entry.get("result") or {}

        state, code, ms = classify(result)

        rows.append({
            "id": target["id"],
            "country": probe.get("country"),
            "city": probe.get("city"),
            "asn": probe.get("asn"),
            "status": state,
            "http_code": code,
            "response_ms": ms
        })

    return rows


def measure(target, locations):
    try:
        measurement_id = start_measurement(
            target, locations
        )

        measurement = wait_measurement(
            measurement_id
        )

        return (
            target["id"],
            summarize(target, measurement)
        )

    except urllib.error.HTTPError as error:
        print(
            target["id"],
            "Globalping API HTTP",
            error.code,
            flush=True
        )

    except Exception as error:
        print(
            target["id"],
            type(error).__name__,
            flush=True
        )

    return target["id"], []


def main():
    if not TOKEN:
        print(
            "GLOBALPING_TOKEN is missing",
            flush=True
        )
        return

    print("Starting regional measurements", flush=True)

    # 기본 위키를 먼저 측정하여 노드 확보
    try:
        first_id = start_measurement(
            TARGETS[0], LOCATIONS
        )

        first = wait_measurement(first_id)

        results = {
            TARGETS[0]["id"]: summarize(
                TARGETS[0], first
            )
        }

    except urllib.error.HTTPError as error:
        print(
            "Globalping API HTTP",
            error.code,
            flush=True
        )
        return

    except Exception as error:
        print(
            type(error).__name__,
            flush=True
        )
        return

    # 나머지 서비스는 동일한 노드를 재사용
    with ThreadPoolExecutor(max_workers=3) as pool:
        for service_id, rows in pool.map(
            lambda target: measure(
                target, first_id
            ),
            TARGETS[1:]
        ):
            results[service_id] = rows

    # 응답 본문, HTTP 헤더, IP 주소는 출력하지 않음
    print("\n===== Regional measurement results =====")

    for target in TARGETS:
        service_id = target["id"]

        print("\n[" + service_id + "]")

        rows = results.get(service_id, [])

        if not rows:
            print("No measurement data")
            continue

        for row in rows:
            print(
                row["country"],
                row["city"],
                "ASN:", row["asn"],
                "HTTP:", row["http_code"],
                "MS:", row["response_ms"],
                "STATUS:", row["status"],
                flush=True
            )

    print("\nRegional measurements completed")


if __name__ == "__main__":
    main()