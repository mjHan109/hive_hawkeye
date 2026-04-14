/** NMS `### NMS 로그 타임라인` 마크다운 파싱·Trace 패널 DOM */

function extractNmsLogTimelineMarkdown(reply) {
  if (!reply || typeof reply !== "string") return null;
  const idx = reply.search(/###\s+NMS 로그 타임라인/);
  if (idx < 0) return null;
  const tail = reply.slice(idx);
  const next = tail.slice(1).search(/\n###\s/);
  const block = next < 0 ? tail : tail.slice(0, next + 1);
  return block.trim();
}

function parseNmsTimelineMarkdown(block) {
  if (!block) return { kind: "none" };
  if (/###\s+NMS 로그 타임라인 조회 실패/.test(block)) {
    const codeM = block.match(/`([^`]+)`/);
    const msg = block.replace(/^[\s\S]*?—\s*/m, "").trim() || block;
    return { kind: "fail", code: codeM ? codeM[1] : "", message: msg };
  }
  const header = block.match(
    /###\s+NMS 로그 타임라인\s*\(\s*EventID\s+(\d+)(?:\s*\|\s*총\s*([\d,]+)\s*ms)?\s*\)/
  );
  if (!header) return { kind: "raw", text: block };
  const eventId = header[1];
  const totalSpan = header[2] ? parseInt(header[2].replace(/,/g, ""), 10) : null;
  let rest = block.slice(header.index + header[0].length);
  rest = rest.replace(/^\s*\*\*[\d,]+개\*\*[^\n]*\n*/m, "");
  rest = rest.replace(/^\s*\n+/, "");
  const chunks = rest.split(/\n(?=\d+\.\s+`)/).map((c) => c.trim()).filter(Boolean);
  const steps = [];
  for (const chunk of chunks) {
    const m = chunk.match(/^(\d+)\.\s+`([^`]+)`\s+\[([^\]]+)\]\s+\(([^)]+)\)\s*\r?\n+\s*(.+)$/s);
    if (!m) continue;
    const dm = m[4].match(/\+([\d,]+)\s*ms/);
    const deltaMs = dm ? parseInt(dm[1].replace(/,/g, ""), 10) : null;
    steps.push({
      order: parseInt(m[1], 10),
      ts: m[2].trim(),
      component: m[3].trim(),
      deltaMs,
      summary: m[5].trim().split(/\r?\n/)[0].trim(),
    });
  }
  if (/찾지 못했습니다/.test(block) && steps.length === 0) {
    return { kind: "empty", eventId, totalSpan };
  }
  if (steps.length === 0) return { kind: "raw", text: block };
  return { kind: "ok", eventId, totalSpan, steps };
}

function setTraceSummaryEl(summaryEl, statusText, statusClass, latencyText, tokensText) {
  if (!summaryEl) return;
  const sc = statusClass || "";
  summaryEl.innerHTML =
    '<div class="trace-phx-cell"><span class="lbl">상태</span><span class="val ' +
    sc +
    '">' +
    escapeHtml(statusText) +
    "</span></div>" +
    '<div class="trace-phx-cell"><span class="lbl">지연</span><span class="val">' +
    escapeHtml(latencyText) +
    "</span></div>" +
    '<div class="trace-phx-cell"><span class="lbl">토큰</span><span class="val">' +
    escapeHtml(tokensText) +
    "</span></div>";
}

function createTraceSpan(name, durText, bodyText, isGateway) {
  const det = document.createElement("details");
  det.className = "trace-span";
  det.open = false;
  const sum = document.createElement("summary");
  const dot = document.createElement("span");
  dot.className = "trace-span-dot" + (isGateway ? " gateway" : "");
  const nm = document.createElement("span");
  nm.className = "trace-span-name";
  nm.textContent = name;
  const dur = document.createElement("span");
  dur.className = "trace-span-dur";
  dur.textContent = durText;
  sum.appendChild(dot);
  sum.appendChild(nm);
  sum.appendChild(dur);
  const body = document.createElement("div");
  body.className = "trace-span-body";
  body.textContent = bodyText || "";
  det.appendChild(sum);
  det.appendChild(body);
  return det;
}

function renderTraceDashboard(meta, reply) {
  const dash = document.getElementById("trace-dashboard");
  const fallback = document.getElementById("nms-trace-fallback");
  const summaryEl = document.getElementById("trace-phx-summary");
  const spansEl = document.getElementById("trace-phx-spans");
  const subEl = document.getElementById("trace-phx-subtitle");
  const alertEl = document.getElementById("trace-dash-alert");
  if (!dash || !fallback) return;

  const latencyStr =
    meta && typeof meta.elapsed_ms === "number" ? formatMs(meta.elapsed_ms) : "—";
  const tokensStr = traceTokenTotal(meta);

  const block = extractNmsLogTimelineMarkdown(reply);

  function showDashMiniGatewayOnly() {
    dash.hidden = false;
    fallback.hidden = true;
    if (subEl) subEl.textContent = "";
    setTraceSummaryEl(summaryEl, "정상", "", latencyStr, tokensStr);
    if (spansEl) spansEl.innerHTML = "";
    if (alertEl) alertEl.hidden = true;
  }

  if (!block) {
    if (meta && typeof meta.elapsed_ms === "number") {
      showDashMiniGatewayOnly();
    } else {
      dash.hidden = true;
      fallback.hidden = false;
      fallback.textContent = "해당 요약 없음.";
      fallback.classList.add("empty");
    }
    return;
  }

  fallback.hidden = true;
  fallback.classList.remove("empty");

  const parsed = parseNmsTimelineMarkdown(block);

  if (parsed.kind === "fail") {
    dash.hidden = false;
    if (subEl) subEl.textContent = "";
    setTraceSummaryEl(summaryEl, "오류", "err", "—", "—");
    if (spansEl) spansEl.innerHTML = "";
    if (alertEl) {
      alertEl.hidden = false;
      alertEl.textContent =
        (parsed.code ? "[" + parsed.code + "] " : "") + (parsed.message || "");
    }
    return;
  }

  if (parsed.kind === "raw") {
    dash.hidden = true;
    fallback.hidden = false;
    fallback.textContent = block;
    if (alertEl) alertEl.hidden = true;
    return;
  }

  if (parsed.kind === "empty") {
    dash.hidden = false;
    if (subEl)
      subEl.textContent =
        "· EventID " +
        parsed.eventId +
        (parsed.totalSpan != null ? " · 로그 합계 " + formatMs(parsed.totalSpan) : "");
    setTraceSummaryEl(summaryEl, "정상", "", latencyStr, tokensStr);
    if (spansEl) {
      spansEl.innerHTML = "";
      spansEl.appendChild(
        createTraceSpan(
          "로그 단계",
          "—",
          "조건에 맞는 NC_WriteLog 단계가 없습니다.",
          false
        )
      );
    }
    if (alertEl) alertEl.hidden = true;
    return;
  }

  if (parsed.kind !== "ok" || !parsed.steps) {
    dash.hidden = true;
    fallback.hidden = false;
    fallback.textContent = block;
    return;
  }

  const steps = parsed.steps;
  dash.hidden = false;
  if (subEl)
    subEl.textContent =
      "· EventID " +
      parsed.eventId +
      (parsed.totalSpan != null ? " · 로그 합계 " + formatMs(parsed.totalSpan) : "");
  setTraceSummaryEl(summaryEl, "정상", "", latencyStr, tokensStr);
  if (alertEl) alertEl.hidden = true;

  if (spansEl) {
    spansEl.innerHTML = "";
    if (meta && typeof meta.elapsed_ms === "number") {
      spansEl.appendChild(
        createTraceSpan(
          "게이트웨이",
          formatMs(meta.elapsed_ms),
          "브라우저 ↔ NAT HTTP 왕복 (이 채팅 요청)",
          true
        )
      );
    }
    steps.forEach(function (s) {
      const dt = s.deltaMs == null ? "—" : formatMs(s.deltaMs);
      const body = (s.ts ? "시각: " + s.ts + "\n" : "") + (s.summary ? s.summary : "");
      spansEl.appendChild(createTraceSpan(s.component, dt, body, false));
    });
  }
}
