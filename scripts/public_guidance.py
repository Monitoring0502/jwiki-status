PRIMARY = "https://jwiki.kr"
ALTERNATIVE = "https://alt.jwiki.kr"

GRADES = {
    "operational": (0, "정상"),
    "slow": (1, "응답 지연"),
    "degraded": (2, "성능 저하"),
    "severe": (3, "심각한 응답 지연"),
    "partial_down": (4, "일부 접속 장애"),
    "down": (5, "접속 장애"),
    "unknown": (-1, "미확인")
}


def service_grade(service):
    state = service.get("status", "unknown")
    pops = service.get("pops") or {}

    if state == "down":
        return "down"

    if any(
        p.get("status") == "down"
        and not (
            code == "UNKNOWN"
            and service.get("isolated_failure", False)
        )
        for code, p in pops.items()
    ):
        return "partial_down"

    if state == "unknown":
        return "unknown"

    ms = service.get("max_ms")

    if not isinstance(ms, (int, float)):
        ms = service.get("response_ms")

    if isinstance(ms, (int, float)):
        if ms >= 5000:
            return "severe"

        if ms >= 2500:
            return "degraded"

        if ms >= 1500:
            return "slow"

    if state == "degraded":
        return "degraded"

    return "operational"


def route_grade(services, ids):
    grades = [
        service_grade(services.get(sid, {}))
        for sid in ids
    ]

    if all(g == "down" for g in grades):
        return "down"

    if any(
        g in ("down", "partial_down")
        for g in grades
    ):
        return "partial_down"

    worst = max(
        grades,
        key=lambda g: GRADES[g][0]
    )

    if worst in ("severe", "degraded"):
        return worst

    if "unknown" in grades:
        return "unknown"

    return worst


def build_display(status, guidance):
    services = {
        s["id"]: s
        for s in status.get("services", [])
    }

    for service in services.values():
        service["grade"] = service_grade(service)

    cf = route_grade(
        services,
        ("cloudflare", "rhymix")
    )

    gc = route_grade(
        services,
        ("gcore", "rhymix_gcore")
    )

    mode = guidance.get("mode", "unknown")

    cf_label = GRADES[cf][1]
    gc_label = GRADES[gc][1]

    color = "unknown"
    title = "서비스 상태 확인 중"
    message = "최신 접속 상태를 확인하고 있습니다."
    url = None

    if mode == "normal":
        url = PRIMARY

        if cf == "unknown":
            color = "unknown"
            title = "기본 접속 주소 상태 확인 중"
            message = "일부 서비스의 측정 결과를 확인하고 있습니다."
            url = None

        elif GRADES[cf][0] >= 2:
            color = "partial"
            title = "기본 접속 주소 불안정"
            message = (
                "기본 주소의 일부 CDN 경로에서 "
                "문제가 확인됐습니다."
            )
            url = None

        elif GRADES[gc][0] >= 2:
            color = "partial"
            title = "대체 접속 주소 불안정"
            message = (
                "대체 주소의 일부 CDN 경로에서 문제가 "
                "확인됐습니다. 기본 주소를 이용해 주시기 바랍니다."
            )

        elif gc == "unknown":
            color = "normal"
            title = "기본 접속 주소 이용 가능"
            message = (
                "기본 주소를 이용할 수 있습니다. "
                "대체 주소의 상태는 확인 중입니다."
            )

        elif cf == "slow" or gc == "slow":
            color = "normal"
            title = "제이위키 운영 중"
            message = (
                "일부 CDN 경로에서 응답 지연이 확인됐으나 "
                "기본 주소를 이용할 수 있습니다."
            )

        else:
            color = "normal"
            title = "제이위키 정상 운영 중"
            message = (
                "기본 주소와 대체 주소를 "
                "정상적으로 이용하실 수 있습니다."
            )

    elif mode in ("slow_failover", "regional_slow"):
        color = "partial"

        title = (
            "기본 접속 주소 심각한 응답 지연"
            if cf == "severe"
            else "기본 접속 주소 성능 저하"
        )

        message = (
            "기본 주소의 일부 CDN 경로에서 응답이 지연되고 "
            "있습니다. 접속이 불편한 경우 대체 주소를 "
            "이용해 주시기 바랍니다."
        )

        url = ALTERNATIVE

    elif mode in ("failover", "regional_down"):
        color = "failover"
        title = "기본 접속 주소 장애"
        message = (
            "기본 주소의 일부 또는 전체 CDN 경로에서 "
            "접속 장애가 확인됐습니다. "
            "접속이 어려운 경우 대체 주소를 이용해 주시기 바랍니다."
        )
        url = ALTERNATIVE

    elif mode == "partial_alt":
        color = "partial"
        title = "기본 및 대체 접속 주소 불안정"
        message = (
            "기본 주소에 문제가 발생하고 있으며, "
            "대체 주소도 일부 CDN 경로가 불안정할 수 있습니다."
        )
        url = ALTERNATIVE

    elif mode == "primary_down":
        color = "partial"
        title = "기본 접속 주소 불안정"
        message = (
            "기본 주소에서 문제가 확인됐습니다. "
            "대체 주소도 정상 이용을 보장하기 어렵습니다."
        )

    elif mode in (
        "regional_pending",
        "regional_pending_no_alt"
    ):
        color = "partial"
        title = "일부 CDN 경로 정상화 확인 중"

        message = (
            "이전에 문제가 발생한 기본 주소의 "
            "일부 CDN 경로에 대해 정상화 여부를 "
            "확인하고 있습니다."
        )

        cf_label = "정상화 확인 중"

        if cf == "operational":
            message += (
                " 현재 측정 결과를 기준으로 "
                "기본 주소 이용을 권장합니다."
            )
            url = PRIMARY

        elif (
            mode == "regional_pending"
            and gc == "operational"
            and GRADES[cf][0] > GRADES[gc][0]
        ):
            message += (
                " 접속이 불편한 경우 대체 주소를 "
                "이용해 주시기 바랍니다."
            )
            url = ALTERNATIVE

        elif cf == "slow":
            message += (
                " 현재 기본 주소를 이용할 수 있습니다."
            )
            url = PRIMARY

        else:
            message += (
                " 현재 접속 상태를 추가로 확인하고 있습니다."
            )
            url = None

    elif mode == "outage":
        color = "outage"
        title = "제이위키 접속 장애"
        message = (
            "최근 측정에서 기본 및 대체 위키 주소 "
            "모두 접속 장애가 확인됐습니다."
        )

    # 주요 서비스는 정상이나 일부 회선 연결 실패
    if mode == "normal" and color == "normal":
        affected = [
            s for s in services.values()
            if s.get("isolated_failure", False)
        ]

        if affected:
            title = "제이위키 운영 중"

            message = (
                "대부분의 측정 회선에서 정상 접속이 "
                "확인됐습니다. 일부 측정 회선에서 "
                "연결 실패가 확인되어 기본 주소 이용을 "
                "권장합니다."
            )

            url = PRIMARY

            if any(
                s["id"] in ("cloudflare", "rhymix")
                for s in affected
            ):
                cf_label += " (일부 연결 실패)"

            if any(
                s["id"] in ("gcore", "rhymix_gcore")
                for s in affected
            ):
                gc_label += " (일부 연결 실패)"

    return {
        "color": color,
        "title": title,
        "message": message,
        "url": url,
        "primary_status": cf_label,
        "alternative_status": gc_label
    }