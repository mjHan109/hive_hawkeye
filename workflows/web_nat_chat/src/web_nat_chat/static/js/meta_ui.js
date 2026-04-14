/** 어시스턴트 말풍선용 메타 한 줄 (모델명 · 소요 시간 · 토큰) */

/**
 * 서버 meta + 클라이언트 측정 경과(ms) 병합. NAT 가 model 을 unknown 으로 줄 때도 시간·토큰은 표시.
 * @param {object|null|undefined} raw - 게이트웨이 `meta`
 * @param {number|undefined} clientElapsedMs - fetch 왕복 시간(밀리초)
 */
function normalizeAssistantMeta(raw, clientElapsedMs) {
  var o = raw && typeof raw === "object" ? raw : {};
  var elapsed = o.elapsed_ms;
  if (typeof elapsed === "string" && elapsed.trim() !== "" && !isNaN(Number(elapsed))) {
    elapsed = Number(elapsed);
  }
  if (typeof elapsed !== "number" || isNaN(elapsed)) {
    elapsed =
      typeof clientElapsedMs === "number" && !isNaN(clientElapsedMs) ? clientElapsedMs : undefined;
  }
  var usage = o.usage;
  if (!usage || typeof usage !== "object") usage = undefined;
  var model = o.model;
  if (model === "unknown-model" || model === "unknown") model = undefined;
  if (model != null) model = String(model);
  return { model: model, elapsed_ms: elapsed, usage: usage };
}

/**
 * @param {object|null} meta - { model?, elapsed_ms?, usage? }
 * @returns {string} 비어 있으면 ""
 */
function formatAssistantMetaLine(meta) {
  if (!meta) return "";
  var model = meta.model;
  if (model === "unknown-model" || model === "unknown") model = null;
  var parts = [];
  if (typeof meta.elapsed_ms === "number" && !isNaN(meta.elapsed_ms)) {
    var ms = meta.elapsed_ms;
    parts.push(ms >= 1000 ? (ms / 1000).toFixed(1) + "s" : ms + "ms");
  }
  var u = meta.usage;
  if (u && typeof u === "object") {
    var pt = u.prompt_tokens;
    var ct = u.completion_tokens;
    var tt = u.total_tokens;
    if (pt != null || ct != null || tt != null) {
      var total =
        tt != null && tt !== ""
          ? Number(tt)
          : (Number(pt || 0) + Number(ct || 0));
      if (!isNaN(total)) parts.push(total.toLocaleString() + " 토큰");
    }
  }
  if (!model && !parts.length) return "";
  var tail = parts.length ? parts.join(" · ") : "";
  if (model && tail) return model + " · " + tail;
  if (model) return model;
  return tail;
}

/** 세션 전환·새 채팅 시 (상단 관측 패널 제거 후 noop) */
function resetChatObsUi() {}
