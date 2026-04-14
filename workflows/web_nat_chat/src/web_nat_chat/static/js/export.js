/** 마크다운 표 추출·CSV·파일 다운로드 */

function triggerDownload(filename, mime, body) {
  const blob = new Blob([body], { type: mime });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  URL.revokeObjectURL(a.href);
}

function splitPipeRow(line) {
  const t = line.trim();
  if (!t.startsWith("|")) return null;
  const parts = t.split("|");
  if (parts.length < 3) return null;
  return parts.slice(1, -1).map((c) => c.trim());
}

function isSeparatorRow(cells) {
  if (!cells || !cells.length) return false;
  return cells.every((c) => /^[\s\-:\u2500-\u257F]+$/.test(c));
}

function parseFirstMarkdownTable(md) {
  const lines = md.split(/\r?\n/);
  for (let i = 0; i < lines.length - 2; i++) {
    const header = splitPipeRow(lines[i]);
    if (!header || header.length < 2) continue;
    const sep = splitPipeRow(lines[i + 1]);
    if (!sep || !isSeparatorRow(sep) || sep.length !== header.length) continue;
    const rows = [];
    for (let j = i + 2; j < lines.length; j++) {
      const r = splitPipeRow(lines[j]);
      if (!r) break;
      if (r.length !== header.length) break;
      rows.push(r);
    }
    if (rows.length) return { headers: header, rows };
  }
  return null;
}

function escapeCsvCell(s) {
  const t = String(s == null ? "" : s);
  if (/[",\n\r]/.test(t)) return '"' + t.replace(/"/g, '""') + '"';
  return t;
}

function tableToCsvString(headers, rows) {
  const head = headers.map(escapeCsvCell).join(",");
  const body = rows.map((r) => r.map(escapeCsvCell).join(",")).join("\n");
  return head + (body ? "\n" + body : "");
}

function lastReplyToCsvExport(md) {
  const tbl = parseFirstMarkdownTable(md);
  if (tbl && tbl.headers.length && tbl.rows.length) {
    return { csv: tableToCsvString(tbl.headers, tbl.rows), mode: "table" };
  }
  const lines = md.split(/\r?\n/);
  const esc = (s) => '"' + String(s).replace(/"/g, '""') + '"';
  const csv =
    ["line_no", "text"].join(",") +
    "\n" +
    lines.map((ln, i) => [i + 1, esc(ln)].join(",")).join("\n");
  return { csv, mode: "fallback" };
}
