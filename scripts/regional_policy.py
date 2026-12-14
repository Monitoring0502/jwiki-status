import os
import json
import hmac
import hashlib

from datetime import datetime, timezone, timedelta
from collections import defaultdict

PRIMARY = ("cloudflare", "rhymix")
ALTERNATIVE = ("gcore", "rhymix_gcore")

VALID = {"operational", "degraded", "down"}
BAD = {"degraded", "down"}

MIN_ASNS = 2
RECOVERY_WINDOW = timedelta(minutes=30)
RECOVERY_MAX_GAP = timedelta(minutes=10)


def route_key(row):
    service = row.get("service")
    pop = row.get("pop")

    if pop:
        identity = [service, "pop", pop]
    else:
        identity = [
            service,
            "network",
            row.get("city"),
            row.get("asn")
        ]

    secret = os.environ["REGIONAL_STATE_KEY"]

    return hmac.new(
        secret.encode(),
        json.dumps(identity).encode(),
        hashlib.sha256
    ).hexdigest()


def regional_rows(regional, now):
    try:
        measured = datetime.fromisoformat(
            regional["updated_at"]
        )

        if not timedelta(0) <= now - measured <= timedelta(minutes=3):
            return []

    except (KeyError, ValueError, TypeError):
        return []

    return [
        r for r in regional.get("observations", [])
        if r.get("service") in PRIMARY + ALTERNATIVE
        and r.get("status") in VALID
        and r.get("asn")
    ]


def evaluate(services, regional, state, now, new_sample, gap):
    rows = [
        dict(row)
        for row in regional_rows(regional, now)
    ]

    metrics = regional.get("public_metrics", {})

    # 단일 거점 미확인 연결 실패는
    # 자동 대체 접속 판단에서 제외
    rows = [
        row for row in rows
        if not (
            metrics.get(
                row["service"], {}
            ).get("isolated_failure", False)
            and row["status"] == "down"
            and (
                not row.get("pop")
                or row.get("pop") == "UNKNOWN"
            )
        )
    ]

    # 1.5~2.5초 미만은 응답 지연으로 표시하되
    # 대체 접속 판단에서는 접속 가능한 상태로 처리
    for row in rows:
        ms = row.get("response_ms")

        if (
            row["status"] == "degraded"
            and isinstance(ms, (int, float))
            and ms < 2500
        ):
            row["status"] = "operational"

    grouped = {
        sid: [
            r for r in rows
            if r["service"] == sid
        ]
        for sid in PRIMARY + ALTERNATIVE
    }

    def enough(sid):
        return len({
            r["asn"] for r in grouped[sid]
        }) >= MIN_ASNS

    def effective(sid):
        local = grouped[sid]

        # 국내 측정에서 이상이 확인되면
        # 해외 정상 응답으로 덮어쓰지 않는다.
        if local:
            states = [r["status"] for r in local]

            if "down" in states:
                return "down"

            if "degraded" in states:
                return "degraded"

            if enough(sid):
                return "operational"

        return services.get(sid, "unknown")

    def all_down(sid):
        if enough(sid):
            return all(
                r["status"] == "down"
                for r in grouped[sid]
            )

        # 일부 국내 노드가 응답했다면
        # 전체 장애로 판정하지 않는다.
        if grouped[sid]:
            return False

        return services.get(sid) == "down"

    effective_states = {
        sid: effective(sid)
        for sid in PRIMARY + ALTERNATIVE
    }

    cf = [
        effective_states[sid]
        for sid in PRIMARY
    ]

    gc = [
        effective_states[sid]
        for sid in ALTERNATIVE
    ]

    # 장애 PoP별 복구 확인 상태
    pending = state.get("regional_pending", {})

    observations = defaultdict(list)

    for row in rows:
        if row["service"] in PRIMARY:
            key = route_key(row)

            observations[key].append(
                row["status"]
            )

    if new_sample:
        if gap:
            pending = {
                key: 0 for key in pending
            }

        # 새 장애 또는 응답 지연 기억
        for key, values in observations.items():
            if any(v in BAD for v in values):
                pending[key] = 0

        # 장애가 발생했던 경로의 복구 검증
        for key in list(pending):
            values = observations.get(key, [])

            if values and all(
                v == "operational"
                for v in values
            ):
                pending[key] += 1

                if pending[key] >= 2:
                    del pending[key]

            else:
                # 해당 PoP를 다시 측정하지 못했다면
                # 복구 확인 횟수를 인정하지 않는다.
                pending[key] = 0

        # Alternative recovery evidence when the original PoP is no longer
        # selected by the regional probes. Never rely on overseas fallback.
        verified_healthy = bool(pending) and all(
            enough(sid)
            and all(r["status"] == "operational" for r in grouped[sid])
            for sid in PRIMARY
        )

        if verified_healthy:
            sampled = datetime.fromisoformat(regional["updated_at"])
            try:
                since = datetime.fromisoformat(state["regional_healthy_since"])
                last = datetime.fromisoformat(state["regional_healthy_last"])
                consecutive = (
                    not gap
                    and since <= last < sampled
                    and sampled - last <= RECOVERY_MAX_GAP
                )
            except (KeyError, ValueError, TypeError):
                consecutive = False

            if not consecutive:
                since = sampled

            state["regional_healthy_since"] = since.isoformat()
            state["regional_healthy_last"] = sampled.isoformat()

            if sampled - since >= RECOVERY_WINDOW:
                pending.clear()

        if not verified_healthy or not pending:
            state.pop("regional_healthy_since", None)
            state.pop("regional_healthy_last", None)

        state["regional_pending"] = pending

    if all_down("cloudflare") and all_down("gcore"):
        return "outage"

    # 기본 경로가 모두 정상인 경우
    if all(s == "operational" for s in cf):

        if pending:
            if all(s == "operational" for s in gc):
                return "regional_pending"

            return "regional_pending_no_alt"

        return "normal"

    cf_down = "down" in cf
    cf_slow = "degraded" in cf

    if not cf_down and not cf_slow:
        if pending:
            if all(s == "operational" for s in gc):
                return "regional_pending"

            return "regional_pending_no_alt"

        return "unknown"

    # 도시 및 ASN이 동일한 유일한 측정 결과끼리
    # 기본 주소와 대체 주소를 비교한다.
    pairs = defaultdict(list)

    for row in rows:
        key = (
            row["service"],
            row.get("city"),
            row.get("asn")
        )

        pairs[key].append(row["status"])

    def paired_status(sid, row):
        values = pairs.get((
            sid,
            row.get("city"),
            row.get("asn")
        ), [])

        return values[0] if len(values) == 1 else "unknown"

    affected = [
        r for r in rows
        if r["service"] in PRIMARY
        and r["status"] in BAD
    ]

    if affected:
        verified = []

        for row in affected:
            alt_wiki = paired_status("gcore", row)
            alt_community = paired_status(
                "rhymix_gcore", row
            )

            verified.append(
                alt_wiki == "operational"
                and alt_community == "operational"
            )

        if all(verified):
            return (
                "regional_down"
                if cf_down
                else "regional_slow"
            )

        if any(verified):
            return "partial_alt"

        return "primary_down"

    # 국내 측정 부족 시 기존 GitHub 측정 사용
    if all(s == "operational" for s in gc):
        return (
            "failover"
            if cf_down
            else "slow_failover"
        )

    if effective_states["gcore"] in (
        "operational", "degraded"
    ):
        return "partial_alt"

    return "primary_down"