/** Hive graph step visualization — renders per-node execution below chat bubbles.
 *
 * When meta.hive_steps is present, shows a collapsible pipeline:
 *   intake (2.1s) → nat-query (28.3s, nat_chat) → respond (8.1s)
 *
 * Reuses the existing trace-span CSS from nms_trace.js / app.css.
 */

var _HIVE_NODE_LABELS = {
  "intake": "Intake",
  "nat-query": "NAT Query",
  "respond": "Respond",
  "error-notify": "Error",
};

var _HIVE_NODE_ICONS = {
  "intake": "\u2709",        // ✉
  "nat-query": "\u26A1",     // ⚡
  "respond": "\u2705",       // ✅
  "error-notify": "\u26A0",  // ⚠
};

/**
 * Build a Hive step trace element from meta.
 * @param {object} meta - { hive_steps, hive_path, hive_total_ms, elapsed_ms }
 * @returns {HTMLElement|null}
 */
function buildHiveTraceEl(meta) {
  if (!meta || !Array.isArray(meta.hive_steps) || meta.hive_steps.length === 0) return null;

  var steps = meta.hive_steps;
  var totalMs = meta.hive_total_ms || meta.elapsed_ms || 0;
  var path = meta.hive_path || steps.map(function(s) { return s.node; }).join(" \u2192 ");

  var wrap = document.createElement("div");
  wrap.className = "hive-trace";

  // Header: collapsible summary
  var details = document.createElement("details");
  details.className = "hive-trace-details";
  details.open = false;

  var summary = document.createElement("summary");
  summary.className = "hive-trace-summary";

  var badge = document.createElement("span");
  badge.className = "hive-trace-badge";
  badge.textContent = "Hive";

  var pathEl = document.createElement("span");
  pathEl.className = "hive-trace-path";
  pathEl.textContent = path;

  var durEl = document.createElement("span");
  durEl.className = "hive-trace-dur";
  durEl.textContent = typeof formatMs === "function" ? formatMs(totalMs) : (totalMs / 1000).toFixed(1) + "s";

  summary.appendChild(badge);
  summary.appendChild(pathEl);
  summary.appendChild(durEl);
  details.appendChild(summary);

  // Step rows
  var stepsEl = document.createElement("div");
  stepsEl.className = "hive-trace-steps";

  steps.forEach(function(step) {
    var row = document.createElement("div");
    row.className = "hive-trace-step";

    var icon = document.createElement("span");
    icon.className = "hive-trace-step-icon";
    icon.textContent = _HIVE_NODE_ICONS[step.node] || "\u25CF";

    var name = document.createElement("span");
    name.className = "hive-trace-step-name";
    name.textContent = _HIVE_NODE_LABELS[step.node] || step.node;

    var dur = document.createElement("span");
    dur.className = "hive-trace-step-dur";
    dur.textContent = typeof formatMs === "function" ? formatMs(step.elapsed_ms) : (step.elapsed_ms / 1000).toFixed(1) + "s";

    var info = document.createElement("span");
    info.className = "hive-trace-step-info";
    var infoParts = [];
    if (step.tools_called && step.tools_called.length > 0) {
      infoParts.push(step.tools_called.join(", "));
    }
    if (step.model) {
      infoParts.push(step.model);
    }
    if (step.judge) {
      infoParts.push("judge: " + step.judge);
    }
    info.textContent = infoParts.join(" \u00B7 ");

    row.appendChild(icon);
    row.appendChild(name);
    row.appendChild(dur);
    if (infoParts.length > 0) row.appendChild(info);

    stepsEl.appendChild(row);
  });

  details.appendChild(stepsEl);
  wrap.appendChild(details);
  return wrap;
}
