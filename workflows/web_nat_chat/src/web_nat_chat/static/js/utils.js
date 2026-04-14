/** 공통: 이스케이프·시간·토큰 표시 */
function escapeHtml(s) {
  const d = document.createElement("div");
  d.textContent = s;
  return d.innerHTML;
}

function formatMs(ms) {
  if (ms == null || typeof ms !== "number" || isNaN(ms)) return "—";
  return ms >= 1000 ? (ms / 1000).toFixed(2) + " s" : ms.toLocaleString() + " ms";
}

function traceTokenTotal(meta) {
  if (!meta || !meta.usage) return "—";
  const u = meta.usage;
  const total =
    u.total_tokens != null
      ? u.total_tokens
      : (u.prompt_tokens || 0) + (u.completion_tokens || 0);
  return total.toLocaleString();
}
