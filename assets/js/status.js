"use strict";

let statusData = {};
let history = [];
let providerData = {};
let notices = [];
let guidanceData = {};
let alertData = [];

const $ = id => document.getElementById(id);

const labels = {
    operational: "정상",
    degraded: "응답 지연",
    down: "접속 장애",
    unknown: "미확인",
    none: "정상",
    minor: "일부 장애",
    major: "주요 장애",
    critical: "심각한 장애",
    up: "정상",
    hasissues: "서비스 이상",
    undermaintenance: "점검 중",
    under_maintenance: "점검 중",
    scheduled: "점검 예정",
    in_progress: "점검 중",
    investigating: "조사 중",
    identified: "원인 확인",
    monitoring: "복구 확인 중",
    resolved: "복구 완료",
    completed: "완료",
    ended: "공식 활성 공지 종료"
};

const dateKey = date =>
    new Intl.DateTimeFormat("en-CA", {
        timeZone: "Asia/Seoul",
        year: "numeric",
        month: "2-digit",
        day: "2-digit"
    }).format(new Date(date));

function escapeHTML(value) {
    return String(value ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
}

function formatDate(value) {
    if (!value) return "-";

    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);

    return date.toLocaleString("ko-KR", {
        timeZone: "Asia/Seoul",
        hour12: false
    });
}

function formatMs(value) {
    if (value === null || value === undefined) return "-";
    return value >= 1000
        ? (value / 1000).toFixed(2) + " s"
        : Math.round(value) + " ms";
}

function stale(value) {
    if (!value) return true;

    const age = Date.now() - new Date(value).getTime();

    return !Number.isFinite(age) || age > 20 * 60 * 1000;
}

async function loadJSON(path, fallback = null) {
    try {
        const url = new URL(path, window.location.href);

        url.searchParams.set("_t", Date.now());

        const response = await fetch(url.toString(), {
            cache: "no-store",
            signal: AbortSignal.timeout(15000)
        });

        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }

        return await response.json();

    } catch (error) {
        console.error(path, error);
        return fallback;
    }
}

function setTheme(theme) {
    document.documentElement.dataset.theme = theme;

    const button = $("theme-toggle");
    const isDark = theme === "dark";

    const label = isDark
        ? "라이트 모드로 전환"
        : "다크 모드로 전환";

    button.setAttribute("aria-label", label);
    button.setAttribute("title", label);

    button.innerHTML = isDark
        ? `<svg width="23" height="23"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.8"
                stroke-linecap="round"
                aria-hidden="true">
                <circle cx="12" cy="12" r="4"/>
                <path d="M12 2v2M12 20v2
                         M2 12h2M20 12h2
                         M4.93 4.93l1.42 1.42
                         M17.65 17.65l1.42 1.42
                         M4.93 19.07l1.42-1.42
                         M17.65 6.35l1.42-1.42"/>
           </svg>`
        : `<svg width="23" height="23"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.8"
                stroke-linecap="round"
                stroke-linejoin="round"
                aria-hidden="true">
                <path d="M20.9 13.35
                         A9 9 0 0 1 10.65 3.1
                         A9 9 0 1 0 20.9 13.35Z"/>
           </svg>`;

    drawChart();
}

function calculateMetrics(id, hours) {
    const cutoff = Date.now() - hours * 3600000;

    const samples = history
        .filter(item =>
            new Date(item.time).getTime() >= cutoff
        )
        .map(item => item.services?.[id])
        .filter(item =>
            item && item.status !== "unknown"
        );

    if (!samples.length) {
        return {
            uptime: null,
            avg: null,
            max: null,
            count: 0
        };
    }

    const available = samples.filter(
        item => item.status !== "down"
    );

    // 응답 시간 통계에는 국내 측정값만 사용
    const domestic = available.filter(
        item => item.source === "korea"
    );

    const times = domestic
        .map(item => item.ms)
        .filter(Number.isFinite);

    const maximums = domestic
        .map(item => item.max_ms ?? item.ms)
        .filter(Number.isFinite);

    return {
        uptime: available.length / samples.length * 100,

        avg: times.length
            ? times.reduce((a, b) => a + b, 0) / times.length
            : null,

        max: maximums.length
            ? Math.max(...maximums)
            : null,

        count: samples.length
    };
}

// Daily colours describe availability and sustained disruption, not every
// transient delay. Raw measurements remain available in the charts.
function dailyGrade(day) {
    if (!day || day.total < 6) return "unknown";

    const uptime = (day.total - day.down) / day.total;
    if (uptime < 0.95) return "down";

    const sustained = day.longestIssueRun >= 3 ||
        (day.issues >= 3 && day.issues / day.total >= 0.05);

    return uptime < 0.995 || sustained ? "degraded" : "operational";
}

function dailyStatus(id) {
    const days = new Map();

    // Sort a copy so consecutive measurements are evaluated chronologically.
    for (const record of [...history].sort((a, b) =>
        Date.parse(a.time) - Date.parse(b.time)
    )) {
        const key = dateKey(record.time);
        const value = record.services?.[id];
        if (!value || !["operational", "degraded", "down"].includes(value.status)) {
            const day = days.get(key);
            if (day) {
                day.issueRun = 0;
                day.previousTime = null;
            }
            continue;
        }

        const time = Date.parse(record.time);
        const day = days.get(key) || {
            total: 0, down: 0, issues: 0,
            issueRun: 0, longestIssueRun: 0, previousTime: null
        };

        const ms = value.max_ms ?? value.ms;
        const partialDown = Object.values(value.pops ?? {}).some(
            pop => pop.status === "down"
        );
        const issue = value.status === "down" || partialDown ||
            (Number.isFinite(ms) ? ms >= 2500 : value.status === "degraded");

        day.total++;
        if (value.status === "down") day.down++;
        if (issue) {
            day.issues++;
            day.issueRun = day.previousTime !== null &&
                time - day.previousTime <= 10 * 60 * 1000
                ? day.issueRun + 1 : 1;
            day.longestIssueRun = Math.max(day.longestIssueRun, day.issueRun);
        } else {
            day.issueRun = 0;
        }
        day.previousTime = time;
        days.set(key, day);
    }

    return Array.from({ length: 90 }, (_, i) => {
        const date = new Date(
            Date.now() - (89 - i) * 86400000
        );

        const key = dateKey(date);
        const day = days.get(key);
        const state = dailyGrade(day);
        let detail = "\uCE21\uC815 \uAE30\uB85D \uC5C6\uC74C";

        if (day) {
            const uptime = (
                (day.total - day.down) / day.total * 100
            ).toFixed(2);
            detail = `${uptime}% | \uCE21\uC815 ${day.total}\uD68C | \uC9C0\uC5F0\u00B7\uC7A5\uC560 ${day.issues}\uD68C`;
            if (state === "unknown") {
                detail += " (\uCE21\uC815 \uBD80\uC871)";
            }
        }

        return `
            <span class="uptime-day ${state}"
                title="${escapeHTML(key + ": " + detail)}">
            </span>`;
    }).join("");
}

const POP_NAMES = {
    ICN: "서울",
    KIX: "오사카",
    NRT: "도쿄",
    HND: "도쿄",
    HKG: "홍콩",
    LAX: "로스앤젤레스",
    SJC: "산호세",
    SFO: "샌프란시스코",
    SEA: "시애틀",
    SIN: "싱가포르",
    TPE: "타이베이",
    PUS: "부산",
    PDX: "포틀랜드",
    UNKNOWN: "거점 미확인"
};

function performanceGrade(state, ms, suppliedGrade = null) {
    const grades = {
        operational: {
            label: "정상",
            css: "operational"
        },
        slow: {
            label: "응답 지연",
            css: "slow"
        },
        degraded: {
            label: "성능 저하",
            css: "degraded"
        },
        severe: {
            label: "심각한 응답 지연",
            css: "severe"
        },
        partial_down: {
            label: "일부 접속 장애",
            css: "down"
        },
        down: {
            label: "접속 장애",
            css: "down"
        },
        unknown: {
            label: "미확인",
            css: "unknown"
        }
    };

    if (state === "unknown") {
        return grades.unknown;
    }

    if (suppliedGrade && grades[suppliedGrade]) {
        return grades[suppliedGrade];
    }

    if (state === "down") {
        return grades.down;
    }

    if (Number.isFinite(ms)) {
        if (ms >= 5000) return grades.severe;
        if (ms >= 2500) return grades.degraded;
        if (ms >= 1500) return grades.slow;
    }

    return state === "degraded"
        ? grades.degraded
        : grades.operational;
}

function popName(code) {
    return POP_NAMES[code]
        ? code === "UNKNOWN"
            ? POP_NAMES[code]
            : `${POP_NAMES[code]} (${code})`
        : code;
}

const openedPopDetails = new Set();

function popStatistics(id, currentPops = {}) {
    const now = Date.now();

    const records = history
        .filter(row => {
            const time = new Date(row.time).getTime();

            return time >= now - 12 * 3600000
                && time <= now;
        })
        .sort((a, b) =>
            new Date(b.time) - new Date(a.time)
        );

    const codes = new Set(
        Object.keys(currentPops)
    );

    const knownCodes = [
        "ICN", "KIX", "NRT", "HKG", "LAX"
    ];

    knownCodes.forEach(code => codes.add(code));

    for (const row of records) {
        const pops = row.services?.[id]?.pops || {};

        Object.keys(pops).forEach(
            code => codes.add(code)
        );
    }

    function average(code, hours) {
        let total = 0;
        let count = 0;

        for (const row of records) {
            const time = new Date(row.time).getTime();

            if (time < now - hours * 3600000)
                continue;

            const value =
                row.services?.[id]?.pops?.[code];

            if (
                !value ||
                !Number.isFinite(value.ms) ||
                !Number.isFinite(value.samples) ||
                value.samples <= 0
            ) continue;

            total += value.ms * value.samples;
            count += value.samples;
        }

        return count ? total / count : null;
    }

    return [...codes]
        .filter(code => code !== "UNKNOWN")
        .sort((a, b) => {
        const ai = knownCodes.indexOf(a);
        const bi = knownCodes.indexOf(b);

        return (ai < 0 ? 999 : ai)
            - (bi < 0 ? 999 : bi)
            || a.localeCompare(b);

    }).map(code => {
        const record = records.find(row => {
            const value =
                row.services?.[id]?.pops?.[code];

            return value
                && value.status !== "unknown";
        });

        const latest =
            record?.services?.[id]?.pops?.[code];

        const time = record?.time || null;

        const current = currentPops[code];

        const currentValid =
            current && current.status !== "unknown";

        const old = !currentValid ||
            !time ||
            now - new Date(time).getTime() > 10 * 60000;

        return {
            code,
            latest: latest?.ms ?? null,
            maximum: latest?.max_ms ?? latest?.ms ?? null,
            status: currentValid
                ? current.status
                : latest?.status || "unknown",
            time,
            old,
            avg1: average(code, 1),
            avg6: average(code, 6),
            avg12: average(code, 12)
        };
    });
}

function renderPopDetails(service, expired) {
    const id = service.id;

    const pops = expired
        ? {}
        : service.pops || {};

    const measured = Object.keys(pops)
        .filter(code =>
            code !== "UNKNOWN" &&
            pops[code].status !== "unknown"
        );

    const unlocatedFailures = expired
        ? 0
        : Number(service.unlocated_failures || 0);

    const attempted = Number(
        service.attempted || 0
    );

    const isolated = !expired &&
        service.isolated_failure === true;

    const names = measured.map(popName);

    const statistics = popStatistics(id, pops);

    const problems = measured
        .filter(code =>
            ["down", "degraded"].includes(
                pops[code].status
            )
        );

    const opened = openedPopDetails.has(id)
        ? "open" : "";

    return `
        ${unlocatedFailures > 0 ? `
            <div class="pop-problems">
                <div class="state ${isolated ? "unknown" : "down"}">
                    일부 측정 회선 연결 실패
                    (${unlocatedFailures}/${attempted})
                </div>
            </div>
        ` : ""}

        ${problems.length ? `
            <div class="pop-problems">
                ${problems.map(code => {
                    const grade = performanceGrade(
                        pops[code].status,
                        pops[code].max_ms
                    );

                    const state = grade.css;
                    const label = grade.label;

                    return `
                        <div class="state ${state}">
                            ${escapeHTML(popName(code))}
                            · ${label}
                        </div>
                    `;
                }).join("")}
            </div>
        ` : ""}

        <details class="pop-details"
                 data-service="${id}" ${opened}>

            <summary>
                <span>측정 CDN 거점</span>
                <span class="pop-summary">
                    ${names.length
                        ? escapeHTML(names.join(", "))
                        : "측정 정보 없음"}
                </span>
            </summary>

            <div class="pop-table-wrap">
                <table class="pop-table">
                    <thead>
                        <tr>
                            <th>CDN 거점</th>
                            <th>최근 측정</th>
                            <th>1시간</th>
                            <th>6시간</th>
                            <th>12시간</th>
                        </tr>
                    </thead>
                    <tbody>
                        ${statistics.map(row => {
                            const grade = performanceGrade(
                                row.status,
                                row.maximum
                            );

                            const css = row.old
                                ? "unknown"
                                : grade.css;

                            const time = row.time
                                ? new Date(row.time)
                                    .toLocaleTimeString("ko-KR", {
                                        timeZone: "Asia/Seoul",
                                        hour: "2-digit",
                                        minute: "2-digit",
                                        hour12: false
                                    })
                                : "";

                            let latestText =
                                formatMs(row.latest);

                            if (row.status === "down") {
                                latestText = "접속 오류";
                            }

                            return `
                                <tr>
                                    <td>
                                        ${escapeHTML(
                                            popName(row.code)
                                        )}
                                    </td>
                                    <td>
                                        <span class="state ${css}">
                                            ${escapeHTML(latestText)}
                                        </span>

                                        ${row.old && time ? `
                                            <small class="pop-time">
                                                ${escapeHTML(time)}
                                                · 이전 기록
                                            </small>
                                        ` : ""}
                                    </td>
                                    <td>${formatMs(row.avg1)}</td>
                                    <td>${formatMs(row.avg6)}</td>
                                    <td>${formatMs(row.avg12)}</td>
                                </tr>
                            `;
                        }).join("")}
                    </tbody>
                </table>
            </div>

            <p class="pop-note">
                국내 회선에서 실제 연결된 CDN 거점입니다.
                최근 측정되지 않은 거점은 이전 기록을 표시하며,
                현재 정상 여부를 보장하지 않습니다.
            </p>
        </details>
    `;
}

function renderServices() {
    const services = statusData.services || [];
    const expired = stale(statusData.updated_at);

    // 자동 새로고침 시 상세 정보의 펼침 상태 유지
    document.querySelectorAll(".pop-details")
        .forEach(detail => {
            const id = detail.dataset.service;

            if (detail.open) {
                openedPopDetails.add(id);
            } else {
                openedPopDetails.delete(id);
            }
        });

    $("last-updated").textContent =
        "마지막 측정: " +
        formatDate(statusData.updated_at) +
        (expired ? " · 최신 데이터 미확인" : "");

    if (!services.length) {
        $("services").innerHTML =
            '<div class="empty">측정 기록이 없습니다.</div>';

        return;
    }

    const groups = [
        {
            name: "제이위키",
            ids: ["cloudflare", "gcore"]
        },
        {
            name: "저스트보드",
            ids: ["rhymix", "rhymix_gcore"]
        }
    ];

    function renderCard(s, index) {
        if (!s) {
            return '<div class="service">측정 대기 중</div>';
        }

        const state = expired
            ? "unknown"
            : s.status;

        const grade = performanceGrade(
            state,
            s.max_ms ?? s.response_ms,
            s.grade
        );

        const cdn = index === 0
            ? "Cloudflare"
            : "Gcore";

        const valid = !expired &&
            ["operational", "degraded"].includes(state);

        const m = calculateMetrics(s.id, 2160);

        const source = expired
            ? "최신 측정 정보 미확인"
            : s.measurement_source === "korea"
                ? `최근 측정 평균 · 국내 ${s.samples}개 회선`
                : "최근 측정 · 해외 보조 측정";

        return `
            <div class="service cdn-card">
                <div class="service-top">
                    <span class="cdn-name ${index === 0 ? "cf" : "gc"}">
                        ${cdn}
                    </span>

                    <span class="state ${grade.css}">
                        ${escapeHTML(grade.label)}
                    </span>
                </div>

                <div class="response-large">
                    ${valid ? formatMs(s.response_ms) : "-"}
                </div>

                <div class="response-caption">
                    ${escapeHTML(source)}
                </div>

                <div class="uptime-bar">
                    ${dailyStatus(s.id)}
                </div>

                <div class="uptime-labels">
                    <span>90일 전</span>
                    <span>
                        ${m.uptime === null
                            ? "-"
                            : m.uptime.toFixed(2) + "%"}
                    </span>
                    <span>오늘</span>
                </div>

                <div class="sample-count">
                    가동률 산정 표본 ${m.count}회
                </div>

                ${renderPopDetails(s, expired)}
            </div>
        `;
    }

    $("services").innerHTML = groups.map(group => `
        <div class="service-group">
            <h3>${escapeHTML(group.name)}</h3>
            <div class="cdn-grid">
                ${group.ids.map((id, index) =>
                    renderCard(
                        services.find(s => s.id === id),
                        index
                    )
                ).join("")}
            </div>
        </div>
    `).join("");
}

function safeLink(value) {
    try {
        const url = new URL(value);
        if (url.protocol === "https:") return url.href;
    } catch {}

    return null;
}

function renderProviders() {
    const items = providerData.providers || [];

    function stateClass(state) {
        if (["none", "up", "operational"].includes(state))
            return "operational";

        if (["critical", "major", "down"].includes(state))
            return "down";

        if (state === "unknown")
            return "unknown";

        return "degraded";
    }

    $("providers").innerHTML = items.length
        ? items.map(p => {
            const url = safeLink(p.url);
            const expired = stale(p.updated_at) || p.fetch_error;

            const state = expired
                ? "unknown"
                : p.status;

            const components = p.components || [];

            return `
                <div class="item">
                    <div class="item-top">
                        <span class="item-title">
                            ${url
                                ? `<a href="${escapeHTML(url)}"
                                    target="_blank" rel="noopener">
                                    ${escapeHTML(p.name)}</a>`
                                : escapeHTML(p.name)}
                        </span>

                        <span class="state ${stateClass(state)}">
                            ${escapeHTML(labels[state] || state)}
                        </span>
                    </div>

                    <div class="item-meta">
                        ${escapeHTML(p.description)}
                    </div>

                    ${components.length ? `
                        <details class="provider-details">
                            <summary>세부 운영 상태</summary>

                            <div class="provider-components">
                                ${components.map(c => {
                                    const cs = expired
                                        ? "unknown"
                                        : c.status;

                                    return `
                                        <div class="provider-component">
                                            <span>
                                                ${escapeHTML(c.name)}
                                            </span>
                                            <span class="state ${stateClass(cs)}">
                                                ${escapeHTML(labels[cs] || cs)}
                                            </span>
                                        </div>`;
                                }).join("")}
                            </div>
                        </details>` : ""}

                    <div class="item-meta">
                        마지막 수집:
                        ${escapeHTML(formatDate(p.updated_at))}
                    </div>
                </div>`;
        }).join("")
        : '<div class="empty">공식 상태 정보 수집 대기 중</div>';
}

function renderItems(id, items, empty) {
    $(id).innerHTML = items.length
        ? items.map(item => {
            const url = safeLink(item.url);
            const start = formatDate(item.start);
            const end = item.end
                ? " ~ " + formatDate(item.end) : "";

            return `
                <div class="item">
                    <div class="item-top">
                        <span class="item-title">
                            ${escapeHTML(item.title)}
                        </span>
                        <span class="state">
                            ${escapeHTML(
                                item.stale
                                    ? "최신 상태 미확인"
                                    : labels[item.status] || item.status || ""
                            )}
                        </span>
                    </div>
                    <div class="item-meta">
                        ${escapeHTML(item.provider || "제이위키")}
                        · ${escapeHTML(start + end)}
                    </div>
                    <div class="item-message">
                        ${escapeHTML(item.message || "")}
                    </div>
                    ${url ? `
                        <p><a href="${escapeHTML(url)}"
                            target="_blank" rel="noopener">
                            공식 공지 보기</a></p>` : ""}
                </div>`;
        }).join("")
        : `<div class="empty">${escapeHTML(empty)}</div>`;
}

function renderNotices() {
    const finished = new Set([
        "resolved", "completed", "ended", "cancelled", "canceled"
    ]);

    const active = notices.filter(
        n => !finished.has(n.status)
    );

    const providerFresh = !stale(providerData.updated_at);

    const partialFailure = (providerData.providers || [])
        .some(p => p.fetch_error);

    const noticesVerified = providerFresh && !partialFailure;

    renderItems(
        "maintenance",
        [
            ...(noticesVerified ? providerData.maintenance || [] : []),
            ...active.filter(n => n.type === "maintenance")
        ],
        providerFresh
            ? "수집된 예정 및 진행 중인 점검이 없습니다."
            : "공식 점검 정보 미확인"
    );

    renderItems(
        "incidents",
        [
            ...(noticesVerified ? providerData.incidents || [] : []),
            ...active.filter(n => n.type !== "maintenance")
        ],
        providerFresh
            ? "수집된 활성 장애 및 공지가 없습니다."
            : "공식 장애 정보 미확인"
    );

}

function drawChart() {
    const canvas = $("response-chart");

    if (!canvas) return;

    const ctx = canvas.getContext("2d");
    const w = canvas.clientWidth;
    const h = 280;

    if (!w) return;

    const dpr = window.devicePixelRatio || 1;

    canvas.width = w * dpr;
    canvas.height = h * dpr;

    ctx.scale(dpr, dpr);

    const css = getComputedStyle(document.documentElement);

    const color = css.getPropertyValue("--muted").trim();
    const border = css.getPropertyValue("--border").trim();

    const hours = Number($("chart-period").value || 24);
    const end = Date.now();
    const start = end - hours * 3600000;

    const targets = {
        wiki: ["cloudflare", "gcore"],
        community: ["rhymix", "rhymix_gcore"]
    };

    const ids = targets[$("chart-target").value]
        || targets.wiki;

    const series = [
        { id: ids[0], color: "#f48120" },
        { id: ids[1], color: "#4285d4" }
    ];

    const records = history.filter(
        row => new Date(row.time).getTime() >= start
    );

    const points = records.flatMap(row =>
        series.map(s => {
            const v = row.services?.[s.id];
            return v
                && v.source === "korea"
                && ["operational", "degraded"].includes(v.status)
                ? v.ms : null;
        })
    ).filter(Number.isFinite);

    ctx.font = "11px system-ui";
    ctx.fillStyle = color;

    if (!points.length) {
        ctx.textAlign = "center";
        ctx.fillText("측정 기록 없음", w / 2, h / 2);
        return;
    }

    const max = Math.max(500, ...points) * 1.1;

    const left = 62;
    const right = w - 12;
    const top = 20;
    const bottom = h - 30;

    ctx.textAlign = "right";

    for (let i = 0; i <= 5; i++) {
        const y = bottom - i / 5 * (bottom - top);

        ctx.strokeStyle = border;
        ctx.beginPath();
        ctx.moveTo(left, y);
        ctx.lineTo(right, y);
        ctx.stroke();

        ctx.fillText(formatMs(max * i / 5), left - 6, y + 4);
    }

    ctx.textAlign = "center";

    for (let i = 0; i <= 4; i++) {
        const time = start + i / 4 * (end - start);
        const x = left + i / 4 * (right - left);

        const label = new Date(time).toLocaleString("ko-KR", {
            timeZone: "Asia/Seoul",
            ...(hours === 24
                ? { hour: "2-digit", minute: "2-digit", hour12: false }
                : { month: "numeric", day: "numeric" })
        });

        ctx.fillText(label, x, h - 8);
    }

    for (const s of series) {
        ctx.strokeStyle = s.color;
        ctx.lineWidth = 1.8;
        ctx.beginPath();

        let previous = null;

        for (const row of records) {
            const value = row.services?.[s.id];
            const time = new Date(row.time).getTime();

            if (
                !value ||
                value.source !== "korea" ||
                !["operational", "degraded"].includes(value.status) ||
                !Number.isFinite(value.ms)
            ) {
                previous = null;
                continue;
            }

            const x = left + (time - start) / (end - start)
                * (right - left);

            const y = bottom - value.ms / max
                * (bottom - top);

            if (previous === null || time - previous > 20 * 60000) {
                ctx.moveTo(x, y);
            } else {
                ctx.lineTo(x, y);
            }

            previous = time;
        }

        ctx.stroke();
    }
}

function renderGuidance() {
    const box = $("access-guidance");

    const expired =
        stale(guidanceData.updated_at) ||
        stale(statusData.updated_at) ||
        new Date(guidanceData.updated_at).getTime() !==
        new Date(statusData.updated_at).getTime();

    const primary = "https://jwiki.kr";
    const alternative = "https://alt.jwiki.kr";

    const fallback = {
        color: "unknown",
        title: "서비스 상태 확인 중",
        message: "최신 접속 상태를 확인하고 있습니다.",
        url: null,
        primary_status: "미확인",
        alternative_status: "미확인"
    };

    const info = expired
        ? fallback
        : guidanceData.display || fallback;

    const color = [
        "normal",
        "partial",
        "failover",
        "outage",
        "unknown"
    ].includes(info.color)
        ? info.color
        : "unknown";

    const url = [primary, alternative].includes(info.url)
        ? info.url
        : null;

    const affected = [];

    if (!expired) {
        for (const service of statusData.services || []) {
            const isPrimary = [
                "cloudflare", "rhymix"
            ].includes(service.id);

            const cdn = isPrimary
                ? "Cloudflare"
                : "Gcore";

            const serviceName = [
                "rhymix", "rhymix_gcore"
            ].includes(service.id)
                ? "저스트보드"
                : "제이위키";

            for (const [code, value] of Object.entries(
                service.pops || {}
            )) {
                if (code === "UNKNOWN") {
                    if (
                        value.status === "down" &&
                        !service.isolated_failure
                    ) {
                        affected.push(
                            `${cdn} · ${serviceName} 일부 회선 접속 장애`
                        );
                    }

                    continue;
                }

                const grade = performanceGrade(
                    value.status,
                    value.max_ms ?? value.ms
                );

                if ([
                    "operational",
                    "unknown"
                ].includes(grade.css)) {
                    continue;
                }

                affected.push(
                    `${cdn} ${popName(code)} CDN 경로` +
                    ` · ${serviceName} ${grade.label}`
                );
            }
        }
    }

    const showExplanation =
        affected.length > 0 ||
        ["partial", "failover", "outage"].includes(color);

    box.className = "access-guidance " + color;

    box.innerHTML = `
        <div class="guidance-content">

            <div class="guidance-title">
                ${escapeHTML(info.title)}
            </div>

            <div class="guidance-message">
                ${escapeHTML(info.message)}
            </div>

            ${affected.length ? `
                <div class="guidance-affected">
                    <strong>최근 확인된 CDN 경로 이상</strong>

                    ${affected.map(item => `
                        <div>${escapeHTML(item)}</div>
                    `).join("")}
                </div>
            ` : ""}

            ${showExplanation ? `
                <div class="guidance-explanation">
                    CDN 접속 거점은 인터넷 회선과 네트워크
                    상황에 따라 자동으로 결정됩니다.
                    이용자가 직접 거점을 선택할 수 없으므로,
                    연결된 CDN 경로에 따라 접속 상태가
                    다를 수 있습니다.
                    CDN 경로의 이상이 해당 거점 자체의
                    장애를 의미하는 것은 아닙니다.
                </div>
            ` : ""}

        </div>

        ${url ? `
            <a class="guidance-link"
               href="${url}"
               target="_blank"
               rel="noopener noreferrer">

                ${url === primary
                    ? "기본 주소로 접속"
                    : "대체 주소로 접속"}

            </a>
        ` : ""}
    `;
}

function renderAlerts() {
    const items = Array.isArray(alertData)
        ? [...alertData]
            .sort((a, b) =>
                new Date(b.time) - new Date(a.time)
            )
            .slice(0, 5)
        : [];

    const alternativeTypes = [
        "failover",
        "slow_failover",
        "partial_alt",
        "regional_slow",
        "regional_down"
    ];

    $("access-alerts").innerHTML = items.length
        ? items.map(item => {
            const state = item.type === "normal"
                ? "operational"
                : item.type === "outage"
                ? "down"
                : "degraded";

            const label = item.type === "normal"
                ? "정상화"
                : item.type === "slow_failover"
                ? "응답 지연"
                : alternativeTypes.includes(item.type)
                ? "대체 접속"
                : "접속 장애";

            const url = item.type === "normal"
                ? "https://jwiki.kr"
                : alternativeTypes.includes(item.type)
                ? "https://alt.jwiki.kr"
                : null;

            return `
                <div class="item access-alert"
                     id="${escapeHTML(item.id)}">

                    <div class="item-top">
                        <strong class="item-title">
                            ${escapeHTML(item.title)}
                        </strong>

                        <span class="state ${state}">
                            ${label}
                        </span>
                    </div>

                    <div class="item-meta">
                        ${escapeHTML(formatDate(item.time))}
                    </div>

                    <div class="alert-message">
                        ${escapeHTML(item.message)}
                    </div>

                    ${url ? `
                        <a href="${url}"
                           target="_blank"
                           rel="noopener noreferrer">
                            ${url}
                        </a>
                    ` : ""}
                </div>
            `;
        }).join("")
        : '<div class="empty">기록된 접속 장애가 없습니다.</div>';
}

let refreshing = false;
let lastAcceptedTimestamp = 0;

function renderDashboard() {
    renderServices();
    renderGuidance();
    renderProviders();
    renderNotices();
    renderAlerts();
    drawChart();
}

function acceptDashboard(data) {
    if (!data || data.schema !== 1) {
        return false;
    }

    const stamp = Date.parse(data.updated_at);

    if (!Number.isFinite(stamp)) {
        return false;
    }

    if (
        Date.parse(data.status?.updated_at) !== stamp ||
        Date.parse(data.guidance?.updated_at) !== stamp ||
        !Array.isArray(data.history) ||
        Date.parse(data.history.at(-1)?.time) !== stamp ||
        !Array.isArray(data.status?.services) ||
        !data.guidance?.display ||
        !data.providers ||
        !Array.isArray(data.notices) ||
        !Array.isArray(data.alerts)
    ) {
        return false;
    }

    // 이미 받아온 데이터보다 오래된 기록은 무시
    if (stamp < lastAcceptedTimestamp) {
        return false;
    }

    statusData = data.status;
    guidanceData = data.guidance;
    history = data.history;
    providerData = data.providers;
    notices = data.notices;
    alertData = data.alerts;

    lastAcceptedTimestamp = stamp;

    return true;
}

async function refresh() {
    if (refreshing) return;

    refreshing = true;

    try {
        const data = await loadJSON(
            "https://raw.githubusercontent.com/Monitoring0502/jwiki-status/monitor-data/data/dashboard.json"
        );
        let accepted = acceptDashboard(data);

        // Pages is a last-known snapshot; never replace newer data with it.
        if (!accepted || stale(statusData.updated_at)) {
            const fallback = await loadJSON("data/dashboard.json");
            accepted = acceptDashboard(fallback) || accepted;
        }

        if (!accepted) {
            console.warn(
                "Dashboard update skipped: invalid or older snapshot"
            );
        }

    } catch (error) {
        console.error("Dashboard refresh failed", error);

    } finally {
        refreshing = false;
        renderDashboard();
    }
}

document.addEventListener("DOMContentLoaded", () => {
    const saved = localStorage.getItem("jwiki-status-theme");

    const preferred = window.matchMedia(
        "(prefers-color-scheme: dark)"
    ).matches ? "dark" : "light";

    setTheme(saved || preferred);

    $("theme-toggle").addEventListener("click", () => {
        const next = document.documentElement.dataset.theme === "dark"
            ? "light" : "dark";

        localStorage.setItem("jwiki-status-theme", next);

        setTheme(next);
    });

    $("chart-period").addEventListener("change", drawChart);
    $("chart-target").addEventListener("change", drawChart);
    window.addEventListener("resize", drawChart);

    refresh();
    setInterval(refresh, 60000);
});