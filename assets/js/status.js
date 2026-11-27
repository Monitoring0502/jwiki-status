"use strict";

let statusData = {};
let history = [];
let providerData = {};
let notices = [];
let originData = {};

const $ = id => document.getElementById(id);

const labels = {
    operational: "정상",
    degraded: "성능 저하",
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

async function loadJSON(path, fallback) {
    try {
        const response = await fetch(path, {
            cache: "no-store"
        });

        if (!response.ok) throw new Error(response.status);

        return await response.json();
    } catch (error) {
        console.error(path, error);
        return fallback;
    }
}

function setTheme(theme) {
    document.documentElement.dataset.theme = theme;

    $("theme-toggle").textContent =
        theme === "dark" ? "라이트 모드" : "다크 모드";

    drawChart();
}

function calculateMetrics(id, hours) {
    const cutoff = Date.now() - hours * 3600000;

    const samples = history
        .filter(item => new Date(item.time).getTime() >= cutoff)
        .map(item => item.services?.[id])
        .filter(item => item && item.status !== "unknown");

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

    const times = available
        .map(item => item.ms)
        .filter(Number.isFinite);

    return {
        uptime: available.length / samples.length * 100,
        avg: times.length
            ? times.reduce((a, b) => a + b, 0) / times.length
            : null,
        max: times.length ? Math.max(...times) : null,
        count: samples.length
    };
}

function dailyStatus(id) {
    const days = new Map();

    for (const record of history) {
        const value = record.services?.[id];

        if (!value || value.status === "unknown") continue;

        const key = dateKey(record.time);
        const old = days.get(key) || {
            total: 0, down: 0, slow: 0
        };

        old.total++;

        if (value.status === "down") old.down++;
        if (value.status === "degraded") old.slow++;

        days.set(key, old);
    }

    return Array.from({ length: 90 }, (_, i) => {
        const date = new Date(
            Date.now() - (89 - i) * 86400000
        );

        const key = dateKey(date);
        const day = days.get(key);

        let state = "unknown";
        let detail = "측정 기록 없음";

        if (day) {
            state = day.down
                ? "down"
                : day.slow
                    ? "degraded"
                    : "operational";

            detail = (
                (day.total - day.down) / day.total * 100
            ).toFixed(2) + "%";
        }

        return `
            <span class="uptime-day ${state}"
                title="${escapeHTML(key + ": " + detail)}">
            </span>`;
    }).join("");
}

function renderServices() {
    const services = statusData.services || [];
    const expired = stale(statusData.updated_at);

    $("last-updated").textContent =
        "마지막 측정: " +
        formatDate(statusData.updated_at) +
        (expired ? " · 최신 데이터 미확인" : "");

    if (!services.length) {
        $("services").innerHTML =
            '<div class="empty">측정 기록이 없습니다.</div>';

        renderOverall([]);
        return;
    }

    const groups = [
        {
            name: "위키 문서",
            ids: ["cloudflare", "gcore"]
        },
        {
            name: "MediaWiki API",
            ids: ["mediawiki", "mediawiki_gcore"]
        },
        {
            name: "커뮤니티",
            ids: ["rhymix", "rhymix_gcore"]
        },
        {
            name: "정적 이미지",
            ids: ["static_cf", "static_gc"]
        }
    ];

    function renderCard(s, index) {
        if (!s) {
            return '<div class="service">측정 대기 중</div>';
        }

        const state = expired ? "unknown" : s.status;
        const cdn = index === 0 ? "Cloudflare" : "Gcore";
        const valid = !expired &&
            ["operational", "degraded"].includes(state);

        const m = calculateMetrics(s.id, 2160);
        const recent = calculateMetrics(s.id, 24);

        const samples = history
            .filter(row =>
                new Date(row.time).getTime() >=
                Date.now() - 86400000
            )
            .map(row => row.services?.[s.id])
            .filter(v =>
                v &&
                ["operational", "degraded"].includes(v.status) &&
                Number.isFinite(v.ms)
            )
            .map(v => v.ms)
            .sort((a, b) => a - b);

        function percentile(p) {
            if (!samples.length) return null;

            return samples[
                Math.max(0, Math.ceil(samples.length * p) - 1)
            ];
        }

        return `
            <div class="service cdn-card">
                <div class="service-top">
                    <span class="cdn-name ${index === 0 ? "cf" : "gc"}">
                        ${cdn}
                    </span>
                    <span class="state ${escapeHTML(state)}">
                        ${escapeHTML(labels[state] || state)}
                    </span>
                </div>

                <div class="response-large">
                    ${valid ? formatMs(s.response_ms) : "-"}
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

                <div class="detail-grid">
                    <span>24시간 평균</span>
                    <strong>${formatMs(recent.avg)}</strong>

                    <span>24시간 최대</span>
                    <strong>${formatMs(recent.max)}</strong>

                    <span>p50</span>
                    <strong>${formatMs(percentile(.50))}</strong>

                    <span>p95</span>
                    <strong>${formatMs(percentile(.95))}</strong>

                    <span>p99</span>
                    <strong>${formatMs(percentile(.99))}</strong>

                    <span>HTTP 상태</span>
                    <strong>${expired ? "-" : s.http_code ?? "-"}</strong>
                </div>

                <details class="connection-details">
                    <summary>세부 응답 시간</summary>

                    <div class="detail-grid">
                        <span>DNS 조회</span>
                        <strong>${valid ? formatMs(s.dns_ms) : "-"}</strong>

                        <span>TCP 연결</span>
                        <strong>${valid ? formatMs(s.tcp_ms) : "-"}</strong>

                        <span>TLS 연결</span>
                        <strong>${valid ? formatMs(s.tls_ms) : "-"}</strong>

                        <span>응답 대기</span>
                        <strong>${valid ? formatMs(s.wait_ms) : "-"}</strong>

                        <span>TTFB</span>
                        <strong>${valid ? formatMs(s.ttfb_ms) : "-"}</strong>

                        <span>다운로드</span>
                        <strong>${valid ? formatMs(s.download_ms) : "-"}</strong>

                        <span>CDN 캐시</span>
                        <strong>${valid
                            ? escapeHTML(s.cache_status || "미제공")
                            : "-"}</strong>

                        <span>CDN 노드</span>
                        <strong>${valid
                            ? escapeHTML(s.edge || "미확인")
                            : "-"}</strong>

                        <span>HTTP 버전</span>
                        <strong>${valid
                            ? escapeHTML(s.http_version || "-")
                            : "-"}</strong>
                    </div>
                </details>
            </div>`;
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

    const expectedIds = groups.flatMap(g => g.ids);

    renderOverall(expectedIds.map(id => {
        const service = services.find(s => s.id === id);
        return expired || !service ? "unknown" : service.status;
    }));
}

function renderOverall(states) {
    let state = "unknown";
    let title = "측정 대기 중";
    let description = "최신 운영 상태를 확인할 수 없습니다.";

    if (states.includes("down")) {
        state = states.every(s => s === "down")
            ? "down" : "degraded";

        title = state === "down"
            ? "서비스 접속 장애"
            : "일부 서비스 접속 장애";

        description = "일부 또는 전체 서비스에서 접속 오류가 감지됐습니다.";

    } else if (states.includes("degraded")) {
        state = "degraded";
        title = "일부 서비스 성능 저하";
        description = "평소보다 긴 응답 시간이 감지됐습니다.";

    } else if (states.length && states.every(s => s === "operational")) {
        state = "operational";
        title = "모든 서비스 정상 운영 중";
        description = "최근 외부 측정에서 모든 서비스가 정상 응답했습니다.";
    }

    $("overall").className = "overall " + state;
    $("overall-title").textContent = title;
    $("overall-description").textContent = description;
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

    const past = notices.filter(
        n => finished.has(n.status)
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

    renderItems(
        "past-incidents",
        [...past, ...(providerData.archive || [])]
            .sort((a, b) =>
                new Date(b.start || b.archived_at || 0) -
                new Date(a.start || a.archived_at || 0)
            ),
        "등록된 과거 장애 및 점검 이력이 없습니다."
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
        api: ["mediawiki", "mediawiki_gcore"],
        community: ["rhymix", "rhymix_gcore"],
        static: ["static_cf", "static_gc"]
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
            return v && ["operational", "degraded"].includes(v.status)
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

function renderOrigin() {
    const services = originData.services || [];
    const expired = stale(originData.updated_at);

    $("origin-updated").textContent =
        "마지막 원본 측정: " +
        formatDate(originData.updated_at) +
        (expired ? " · 최신 상태 미확인" : "");

    if (!services.length) {
        $("origin-services").innerHTML =
            '<div class="empty">원본 측정 대기 중</div>';
        return;
    }

    $("origin-services").innerHTML = services.map(s => {
        const state = expired ? "unknown" : s.status;

        return `
            <div class="origin-row">
                <div class="origin-name">
                    <span class="origin-dot ${escapeHTML(state)}"></span>
                    <strong>${escapeHTML(s.name)}</strong>
                </div>

                <div class="origin-time">
                    ${expired ? "-" : formatMs(s.response_ms)}
                </div>

                <span class="state ${escapeHTML(state)}">
                    ${escapeHTML(labels[state] || state)}
                </span>
            </div>`;
    }).join("");
}

async function refresh() {
    [statusData, history, providerData, notices, originData] =
        await Promise.all([
            loadJSON("data/status.json", {}),
            loadJSON("data/history.json", []),
            loadJSON("data/providers.json", {}),
            loadJSON("data/notices.json", []),
            loadJSON("data/origin.json", {})
        ]);

    renderServices();
    renderOrigin();
    renderProviders();
    renderNotices();
    drawChart();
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