import os
import re
import json
import time
import urllib.request
import urllib.error

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from datetime import datetime, timezone
from collections import Counter

OUTPUT = Path(
    os.environ.get("RUNNER_TEMP", "/tmp")
) / "jwiki-regional.json"

API = "https://api.globalping.io/v1"
TOKEN = os.environ.get("GLOBALPING_TOKEN", "").strip()

SLOW_MS = 1500
POLL_TIMEOUT = 45

LOCATIONS = [
    {
        "magic": "South Korea+eyeball-network",
        "limit": 5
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

        headers = result.get("rawHeaders") or ""

        if isinstance(headers, dict):
            headers = "\n".join(
                f"{k}: {v}" for k, v in headers.items()
            )
        elif not isinstance(headers, str):
            headers = str(headers)

        cf_ray = re.search(
            r"^cf-ray:\s*([^\r\n]+)",
            headers,
            re.I | re.M
        )

        gc_id = re.search(
            r"^x-id:\s*([^\r\n]+)",
            headers,
            re.I | re.M
        )

        pop = None

        if cf_ray:
            matched = re.search(
                r"-([A-Z]{3})$",
                cf_ray.group(1).strip(),
                re.I
            )

            if matched:
                pop = matched.group(1).upper()

        gc_edge = (
            gc_id.group(1).strip()
            if gc_id else None
        )

        if gc_edge and target["id"] in (
            "gcore", "rhymix_gcore"
        ):
            prefix = gc_edge.split("-", 1)[0].lower()

            pop = {
                "os1": "KIX",
                "cc1": "NRT",
                "hk2": "HKG",
                "kx": "ICN"
            }.get(prefix)

        rows.append({
            "id": target["id"],
            "country": probe.get("country"),
            "city": probe.get("city"),
            "asn": probe.get("asn"),
            "status": state,
            "http_code": code,
            "response_ms": ms,
            "pop": pop,
            "gcore_edge": gc_edge
        })

        if os.environ.get("REGIONAL_DEBUG") == "1":
            print(
                target["id"],
                probe.get("country"),
                probe.get("city"),
                "HTTP:", code,
                "MS:", ms,
                "POP:", pop or "-",
                "GCORE:", gc_edge or "-",
                flush=True
            )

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

def isolated_failure(rows):
    domestic = [
        r for r in rows
        if r.get("country") == "KR"
    ]

    successful = [
        r for r in domestic
        if r.get("status") in (
            "operational", "degraded"
        )
        and isinstance(
            r.get("response_ms"), (int, float)
        )
    ]

    failed = [
        r for r in domestic
        if r.get("status") == "down"
    ]

    successful_asns = {
        r["asn"] for r in successful
        if r.get("asn")
    }

    return (
        len(domestic) == 5
        and len(successful) == 4
        and len(failed) == 1
        and len(successful_asns) >= 2
        and not re.fullmatch(
            r"[A-Z]{3}",
            str(failed[0].get("pop") or "").upper()
        )
    )

def main():
    # 이전 측정 결과의 재사용 방지
    OUTPUT.unlink(missing_ok=True)

    if not TOKEN:
        print("Globalping token missing")
        return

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

    except Exception as error:
        print(
            "Globalping unavailable:",
            type(error).__name__,
            flush=True
        )
        return

    with ThreadPoolExecutor(max_workers=3) as pool:
        for service_id, rows in pool.map(
            lambda target: measure(target, first_id),
            TARGETS[1:]
        ):
            results[service_id] = rows

    if os.environ.get("REGIONAL_DEBUG") == "1":
        print("\n===== Measurement summary =====", flush=True)

        for target in TARGETS:
            sid = target["id"]
            rows = results.get(sid, [])

            print(
                sid,
                "Total:", len(rows),
                "Valid:", sum(
                    r["status"] in (
                        "operational", "degraded", "down"
                    )
                    for r in rows
                ),
                flush=True
            )

        if any(
            not results.get(target["id"])
            for target in TARGETS
        ):
            raise SystemExit("Incomplete regional measurement")

    # 국내 측정 결과만 장애 자동 판정에 사용
    def probe_key(row):
        return (
            row.get("country"),
            row.get("city"),
            row.get("asn")
        )

    def index_rows(rows):
        domestic = [
            r for r in rows
            if r.get("country") == "KR"
            and r.get("city")
            and r.get("asn")
        ]

        counts = Counter(
            probe_key(r) for r in domestic
        )

        # 동일 도시 및 ASN에 복수 노드가 존재하면
        # 서로 다른 노드를 잘못 연결하지 않도록 제외
        return {
            probe_key(r): r["status"]
            for r in domestic
            if counts[probe_key(r)] == 1
        }

    indexed = {
        sid: index_rows(rows)
        for sid, rows in results.items()
    }

    primary_wiki = indexed.get("cloudflare", {})
    primary_community = indexed.get("rhymix", {})

    alternative_wiki = indexed.get("gcore", {})
    alternative_community = indexed.get(
        "rhymix_gcore", {}
    )

    common = (
        set(primary_wiki)
        & set(primary_community)
        & set(alternative_wiki)
        & set(alternative_community)
    )

    valid = []
    affected = []
    slow = []
    down = []

    for key in common:
        cf = [
            primary_wiki[key],
            primary_community[key]
        ]

        gc = [
            alternative_wiki[key],
            alternative_community[key]
        ]

        if "unknown" in cf:
            continue

        valid.append(key)

        # 대체 경로가 실제로 정상인 경우만
        # 자동 대체 접속 권장 대상으로 집계
        if not all(s == "operational" for s in gc):
            continue

        if "down" in cf:
            down.append(key)
            affected.append(key)

        elif "degraded" in cf:
            slow.append(key)
            affected.append(key)

    valid_asns = len({
        key[2] for key in valid
    })

    output = {
        "updated_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "valid_probes": len(valid),
        "valid_asns": valid_asns,
        "affected_probes": len(affected),
        "slow_probes": len(slow),
        "down_probes": len(down)
    }

    # 공개용 응답 시간 집계
    public_metrics = {}

    for sid, rows in results.items():
        domestic = [
            r for r in rows
            if r.get("country") == "KR"
        ]

        successful = [
            r for r in domestic
            if r.get("status") in (
                "operational", "degraded"
            )
            and isinstance(
                r.get("response_ms"), (int, float)
            )
        ]

        samples = [
            r["response_ms"] for r in successful
        ]

        valid = [
            r for r in domestic
            if r.get("status") in (
                "operational", "degraded", "down"
            )
        ]

        if not valid:
            public_metrics[sid] = {
                "status": "unknown",
                "response_ms": None,
                "max_ms": None,
                "samples": 0
            }
            continue

        if all(r["status"] == "down" for r in valid):
            state = "down"

        elif any(
            r["status"] in ("down", "degraded")
            for r in valid
        ):
            state = "degraded"

        else:
            state = "operational"

        public_metrics[sid] = {
            "status": state,
            "response_ms": (
                round(sum(samples) / len(samples))
                if samples else None
            ),
            "max_ms": (
                round(max(samples))
                if samples else None
            ),
            "samples": len(samples)
        }

    output["public_metrics"] = public_metrics

    output["observations"] = [
        {
            "service": sid,
            "city": row.get("city"),
            "asn": row.get("asn"),
            "pop": row.get("pop"),
            "status": row.get("status"),
            "response_ms": row.get("response_ms")
        }
        for sid, rows in results.items()
        for row in rows
        if row.get("country") == "KR"
    ]

    public_metrics = {}

    for sid, rows in results.items():
        valid = [
            r for r in rows
            if r.get("country") == "KR"
            and r.get("status") in (
                "operational", "degraded", "down"
            )
        ]

        successful = [
            r for r in valid
            if r["status"] in (
                "operational", "degraded"
            )
            and isinstance(
                r.get("response_ms"), (int, float)
            )
        ]

        samples = [
            r["response_ms"] for r in successful
        ]

        asns = len({
            r["asn"] for r in valid
            if r.get("asn")
        })

        if not valid:
            state = "unknown"

        elif asns >= 2 and all(
            r["status"] == "down" for r in valid
        ):
            state = "down"

        elif any(
            r["status"] in ("degraded", "down")
            for r in valid
        ):
            state = "degraded"

        elif asns >= 2:
            state = "operational"

        else:
            state = "unknown"

        public_metrics[sid] = {
            "status": state,
            "response_ms": (
                round(sum(samples) / len(samples))
                if samples else None
            ),
            "max_ms": (
                round(max(samples))
                if samples else None
            ),
            "samples": len(samples)
        }

    output["public_metrics"] = public_metrics

    # CDN 거점별 공개용 집계
    from collections import defaultdict

    pop_metrics = {}

    for sid, rows in results.items():
        grouped = defaultdict(list)

        for row in rows:
            if row.get("country") != "KR":
                continue

            pop = row.get("pop")

            if not isinstance(pop, str):
                pop = "UNKNOWN"

            pop = pop.upper()

            if not re.fullmatch(r"[A-Z]{3}", pop):
                pop = "UNKNOWN"

            grouped[pop].append(row)

        pop_metrics[sid] = {}

        for pop, items in grouped.items():
            states = [
                r.get("status", "unknown")
                for r in items
            ]

            times = [
                r["response_ms"]
                for r in items
                if r.get("status") in (
                    "operational", "degraded"
                )
                and isinstance(
                    r.get("response_ms"), (int, float)
                )
            ]

            if "down" in states:
                state = "down"
            elif "degraded" in states:
                state = "degraded"
            elif "operational" in states:
                state = "operational"
            else:
                state = "unknown"

            pop_metrics[sid][pop] = {
                "status": state,
                "ms": round(sum(times) / len(times))
                    if times else None,
                "max_ms": round(max(times))
                    if times else None,
                "samples": len(times)
            }

    output["pop_metrics"] = pop_metrics

    # 단일 거점 미확인 연결 실패는 별도로 분류
    for sid, rows in results.items():
        metric = output["public_metrics"].get(sid)

        if metric is None:
            continue

        metric["isolated_failure"] = isolated_failure(rows)

        metric["unlocated_failures"] = sum(
            1 for r in rows
            if r.get("country") == "KR"
            and r.get("status") == "down"
            and not re.fullmatch(
                r"[A-Z]{3}",
                str(r.get("pop") or "").upper()
            )
        )

        metric["attempted"] = sum(
            1 for r in rows
            if r.get("country") == "KR"
        )

        if metric["isolated_failure"]:
            maximum = metric.get("max_ms") or 0

            metric["status"] = (
                "degraded"
                if maximum >= SLOW_MS
                else "operational"
            )

    OUTPUT.write_text(
        json.dumps(output),
        encoding="utf-8"
    )

    print(
        "Regional monitoring:",
        "available" if valid_asns >= 2 else "limited",
        flush=True
    )


if __name__ == "__main__":
    main()