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
  var result = { model: model, elapsed_ms: elapsed, usage: usage };
  // Pass through Hive graph step data if present
  if (Array.isArray(o.hive_steps) && o.hive_steps.length > 0) {
    result.hive_steps = o.hive_steps;
    if (o.hive_path) result.hive_path = o.hive_path;
    if (typeof o.hive_total_ms === "number") result.hive_total_ms = o.hive_total_ms;
  }
  return result;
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
  if (Array.isArray(meta.hive_steps) && meta.hive_steps.length > 0) {
    parts.unshift("Hive " + meta.hive_steps.length + " steps");
  }
  if (!model && !parts.length) return "";
  var tail = parts.length ? parts.join(" · ") : "";
  if (model && tail) return model + " · " + tail;
  if (model) return model;
  return tail;
}

/** 세션 전환·새 채팅 시 (상단 관측 패널 제거 후 noop) */
function resetChatObsUi() {}
