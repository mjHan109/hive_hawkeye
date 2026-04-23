/** 칩·채팅·세션(localStorage)·전송 — utils / export / nms_trace / meta_ui / chat_sessions 로드 후 실행 */

const EXAMPLES = [
  { label: "최근 6시간 긴급 알람", text: "최근 6시간 긴급 알람 보여줘" },
  { label: "24h 긴급·높음 이력", text: "지난 24시간 이내 긴급과 높음 등급 알람 이력을 표로 보여줘." },
  { label: "장비별 10건씩 (긴급·높음)", text: "최근 24시간 긴급과 높음 이벤트를 장비별로 각각 10건씩 보여줘." },
  { label: "미복구 긴급 전부", text: "지금 미복구 상태인 긴급 알람을 전부 알려줘." },
  { label: "장비 타입별 건수", text: "미복구 긴급 알람을 장비 타입별로 몇 건씩인지 집계해줘." },
  { label: "지난주 대비 긴급 건수", text: "최근 7일과 그 이전 7일의 긴급 이벤트 건수를 비교해줘. 높음 등급도 포함하려면 같이 집계해줘." },
  { label: "이번 달 타입별 이력", text: "이번 달 긴급·높음 이벤트 이력을 장비 타입별로 몇 건씩인지 집계해줘." },
  { label: "다음 10개 (저장 오프셋)", text: "", preset: "next_page" },
  { label: "시스템 이벤트 최근 24h", text: "최근 24시간 NMS 시스템(솔루션) 이벤트를 요약해줘." },
];

const logEl = document.getElementById("log");
const mainScrollEl = document.querySelector(".main-scroll");
const inputEl = document.getElementById("input");
const sendBtn = document.getElementById("send");
const chipsEl = document.getElementById("chips");
const faqInlineWrap = document.getElementById("faq-inline-wrap");
const faqDockWrap = document.getElementById("faq-dock-wrap");
const chipsDockSlot = document.getElementById("chips-dock-slot");
const sessionListEl = document.getElementById("session-list");
const newChatBtn = document.getElementById("new-chat");

let chatMessages = [];
let lastAssistantReply = "";
const SK_HOURS = "nms_preset_hours";
const SK_OFF = "nms_recent_offset";

let sessionStore = null;

function placeFaqChips(hasMessages) {
  if (!chipsEl || !faqInlineWrap || !faqDockWrap || !chipsDockSlot) return;
  if (hasMessages) {
    chipsDockSlot.appendChild(chipsEl);
    faqDockWrap.hidden = false;
  } else {
    faqInlineWrap.appendChild(chipsEl);
    faqDockWrap.hidden = true;
  }
}

function resolveChatLogPanel() {
  var byId = document.getElementById("chat-log-panel");
  if (byId) return byId;
  if (logEl && typeof logEl.closest === "function") {
    return logEl.closest(".chat-log-panel");
  }
  return null;
}

function updateChatEmptyState() {
  if (!logEl) return;
  var panel = resolveChatLogPanel();
  if (!panel) return;
  var has = logEl.children && logEl.children.length > 0;
  placeFaqChips(has);
  panel.classList.toggle("has-messages", has);
  var empty = document.getElementById("chat-empty-state");
  if (empty) empty.setAttribute("aria-hidden", has ? "true" : "false");
}

function persistStore() {
  if (!sessionStore) return;
  ChatSessions.syncActiveMessages(sessionStore, chatMessages);
  ChatSessions.save(sessionStore);
}

/**
 * 프롬프트 고정 형식: `### 명확히 해 주세요` + blockquote + 번호 목록.
 * @param {HTMLElement} mdRoot - `.msg.bot.msg-md`
 * @param {{ assistantIndex: number, clarifySelected?: number }} ctx
 */
function enhanceNmsClarify(mdRoot, ctx) {
  if (!mdRoot || !ctx || typeof ctx.assistantIndex !== "number") return;
  var h3s = mdRoot.querySelectorAll("h3");
  var target = null;
  for (var i = 0; i < h3s.length; i++) {
    if (h3s[i].textContent.trim() === "명확히 해 주세요") {
      target = h3s[i];
      break;
    }
  }
  if (!target) return;
  var parent = target.parentNode;
  if (!parent) return;
  var wrap = document.createElement("div");
  wrap.className = "nms-clarify";
  parent.insertBefore(wrap, target);
  wrap.appendChild(target);
  var el = wrap.nextElementSibling;
  while (el) {
    var tag = el.tagName;
    var next = el.nextElementSibling;
    if (tag === "BLOCKQUOTE" || tag === "OL") {
      wrap.appendChild(el);
      if (tag === "OL") break;
    } else {
      break;
    }
    el = next;
  }
  var ol = wrap.querySelector("ol");
  if (!ol) return;
  var lis = ol.querySelectorAll(":scope > li");
  lis.forEach(function (li, idx) {
    li.classList.add("nms-clarify-option");
    li.setAttribute("role", "button");
    li.setAttribute("tabindex", "0");
    if (ctx.clarifySelected === idx) {
      li.classList.add("nms-clarify-option--selected");
    }
    function pick() {
      lis.forEach(function (x, j) {
        x.classList.toggle("nms-clarify-option--selected", j === idx);
      });
      var cm = chatMessages[ctx.assistantIndex];
      if (cm && cm.role === "assistant") {
        cm.clarifySelected = idx;
        persistStore();
      }
      var raw = (li.textContent || "").replace(/^\s*\d+\.\s*/, "").trim();
      if (inputEl) inputEl.value = idx + 1 + ". " + raw;
    }
    li.addEventListener("click", pick);
    li.addEventListener("keydown", function (e) {
      if (e.key === "Enter") {
        e.preventDefault();
        pick();
      } else if (e.key === " ") {
        e.preventDefault();
        pick();
      }
    });
  });
}

/**
 * @param {"user"|"bot"} role
 * @param {string} text
 * @param {boolean} isError
 * @param {object|null} [assistantMeta] - formatAssistantMetaLine 용: { model?, elapsed_ms?, usage? }
 * @param {{ assistantIndex?: number, clarifySelected?: number }} [clarifyCtx] - 명확히 해 주세요 블록 UI
 */
function addMsg(role, text, isError, assistantMeta, clarifyCtx) {
  const row = document.createElement("div");
  row.className =
    "msg-row msg-row--" + (isError ? "err" : role === "user" ? "user" : "bot");

  function fillBotBubble(div) {
    if (role === "bot" && !isError && text && typeof marked !== "undefined" && typeof DOMPurify !== "undefined") {
      div.classList.add("msg-md");
      div.innerHTML = DOMPurify.sanitize(
        marked.parse(String(text), { breaks: true, mangle: false, headerIds: false })
      );
      if (clarifyCtx && typeof clarifyCtx.assistantIndex === "number") {
        enhanceNmsClarify(div, clarifyCtx);
      }
    } else {
      div.textContent = text;
    }
  }

  if (role === "user") {
    const stack = document.createElement("div");
    stack.className = "msg-stack msg-stack--user";
    const div = document.createElement("div");
    div.className = "msg user";
    div.textContent = text;
    stack.appendChild(div);
    const av = document.createElement("div");
    av.className = "msg-avatar msg-avatar--user";
    av.setAttribute("aria-hidden", "true");
    av.textContent = "나";
    row.appendChild(stack);
    row.appendChild(av);
  } else {
    const av = document.createElement("div");
    av.className = "msg-avatar msg-avatar--bot";
    av.setAttribute("aria-hidden", "true");
    av.textContent = "AI";
    const stack = document.createElement("div");
    stack.className = "msg-stack";
    if (
      !isError &&
      assistantMeta &&
      typeof formatAssistantMetaLine === "function"
    ) {
      const line = formatAssistantMetaLine(assistantMeta);
      if (line) {
        const metaEl = document.createElement("div");
        metaEl.className = "msg-meta-line";
        metaEl.textContent = line;
        stack.appendChild(metaEl);
      }
    }
    const div = document.createElement("div");
    div.className = "msg " + (isError ? "err" : "bot");
    fillBotBubble(div);
    stack.appendChild(div);
    // Hive graph step trace (if meta.hive_steps present)
    if (!isError && assistantMeta && typeof buildHiveTraceEl === "function") {
      var traceEl = buildHiveTraceEl(assistantMeta);
      if (traceEl) stack.appendChild(traceEl);
    }
    row.appendChild(av);
    row.appendChild(stack);
  }

  logEl.appendChild(row);
  updateChatEmptyState();
  requestAnimationFrame(() => {
    const el = mainScrollEl || logEl;
    el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  });
}

function renderMessagesFromHistory(messages) {
  logEl.innerHTML = "";
  lastAssistantReply = "";
  updateChatEmptyState();
  if (!messages || !messages.length) return;
  messages.forEach(function (m, msgIdx) {
    if (m.role === "user") addMsg("user", m.content, false);
    else if (m.role === "assistant") {
      var am =
        typeof normalizeAssistantMeta === "function"
          ? normalizeAssistantMeta(
              {
                model: m.model,
                elapsed_ms: m.meta_elapsed_ms,
                usage: m.usage,
              },
              undefined
            )
          : null;
      var cctx =
        typeof m.clarifySelected === "number"
          ? { assistantIndex: msgIdx, clarifySelected: m.clarifySelected }
          : { assistantIndex: msgIdx };
      addMsg("bot", m.content, false, am, cctx);
      lastAssistantReply = m.content;
    }
  });
  updateChatEmptyState();
}

function renderSessionList() {
  if (!sessionListEl || !sessionStore) return;
  sessionListEl.innerHTML = "";
  const sorted = ChatSessions.sortedForList(sessionStore);
  const activeId = sessionStore.activeId;
  sorted.forEach(function (s) {
    const li = document.createElement("li");
    li.className = "session-item" + (s.id === activeId ? " session-item--active" : "");
    li.setAttribute("role", "option");
    li.setAttribute("aria-selected", s.id === activeId ? "true" : "false");
    li.dataset.sessionId = s.id;
    const title = document.createElement("span");
    title.className = "session-item-title";
    const display = s.title || "새 채팅";
    title.textContent = display;
    var firstUser = "";
    for (var j = 0; j < (s.messages || []).length; j++) {
      if (s.messages[j].role === "user" && s.messages[j].content) {
        firstUser = String(s.messages[j].content).trim();
        break;
      }
    }
    if (firstUser.length > display.length) {
      title.title = firstUser.length > 400 ? firstUser.slice(0, 400) + "…" : firstUser;
    } else {
      title.title = display === "새 채팅" ? "" : display;
    }
    li.appendChild(title);
    li.addEventListener("click", function () {
      switchToSession(s.id);
    });
    sessionListEl.appendChild(li);
  });
}

function switchToSession(id) {
  if (!sessionStore || id === sessionStore.activeId) return;
  ChatSessions.syncActiveMessages(sessionStore, chatMessages);
  ChatSessions.save(sessionStore);
  var found = null;
  for (var i = 0; i < sessionStore.sessions.length; i++) {
    if (sessionStore.sessions[i].id === id) {
      found = sessionStore.sessions[i];
      break;
    }
  }
  if (!found) return;
  sessionStore.activeId = id;
  chatMessages = found.messages.map(function (m) {
    if (m.role !== "assistant") return { role: m.role, content: m.content };
    var o = { role: m.role, content: m.content };
    if (m.model) o.model = m.model;
    if (typeof m.meta_elapsed_ms === "number") o.meta_elapsed_ms = m.meta_elapsed_ms;
    if (m.usage) o.usage = m.usage;
    return o;
  });
  renderMessagesFromHistory(chatMessages);
  if (typeof resetChatObsUi === "function") resetChatObsUi();
  ChatSessions.save(sessionStore);
  renderSessionList();
}

function startNewChat() {
  if (!sessionStore) return;
  ChatSessions.syncActiveMessages(sessionStore, chatMessages);
  ChatSessions.save(sessionStore);
  ChatSessions.createSession(sessionStore);
  chatMessages = [];
  logEl.innerHTML = "";
  lastAssistantReply = "";
  updateChatEmptyState();
  if (typeof resetChatObsUi === "function") resetChatObsUi();
  ChatSessions.save(sessionStore);
  renderSessionList();
  inputEl.focus();
}

EXAMPLES.forEach((ex) => {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "chip";
  b.textContent = ex.label;
  b.title = ex.text || ex.label;
  b.addEventListener("click", () => {
    if (ex.preset === "next_page") {
      const h = sessionStorage.getItem(SK_HOURS) || "24";
      let off = parseInt(sessionStorage.getItem(SK_OFF) || "0", 10);
      inputEl.value =
        "지난 " + h + "시간 긴급 알람을 offset " + off + " 부터 10건 더 보여줘.";
      sessionStorage.setItem(SK_OFF, String(off + 10));
    } else {
      if (ex.text && ex.text.indexOf("24시간") >= 0) {
        sessionStorage.setItem(SK_HOURS, "24");
        sessionStorage.setItem(SK_OFF, "0");
      }
      inputEl.value = ex.text;
    }
    inputEl.focus();
  });
  chipsEl.appendChild(b);
});

document.getElementById("dl-md").addEventListener("click", () => {
  if (!lastAssistantReply) return;
  triggerDownload("nms-chat.md", "text/markdown;charset=utf-8", lastAssistantReply);
});
document.getElementById("dl-csv").addEventListener("click", () => {
  if (!lastAssistantReply) return;
  const { csv, mode } = lastReplyToCsvExport(lastAssistantReply);
  const name = mode === "table" ? "nms-table.csv" : "nms-chat-lines.csv";
  triggerDownload(name, "text/csv;charset=utf-8", "\uFEFF" + csv);
});

async function send() {
  const message = inputEl.value.trim();
  if (!message) return;
  sendBtn.disabled = true;
  addMsg("user", message);
  chatMessages.push({ role: "user", content: message });
  persistStore();
  renderSessionList();
  inputEl.value = "";
  const reqStart = typeof performance !== "undefined" ? performance.now() : 0;
  try {
    const r = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ messages: chatMessages }),
    });
    const rawText = await r.text();
    let data = {};
    try {
      if (rawText) data = JSON.parse(rawText);
    } catch {
      data = {};
    }
    const clientMs =
      typeof performance !== "undefined" ? Math.round(performance.now() - reqStart) : undefined;
    if (!r.ok) {
      if (!data.error && !data.detail && rawText) {
        data = { error: "요청 실패", detail: rawText.slice(0, 4000) };
      }
      const parts = [];
      if (data.hint) parts.push(String(data.hint));
      parts.push(data.error || "요청 실패");
      if (data.detail) parts.push(String(data.detail).slice(0, 4000));
      addMsg("bot", parts.join("\n\n"), true);
      chatMessages.pop();
      persistStore();
      renderSessionList();
    } else {
      if (rawText && data.reply === undefined && Object.keys(data).length > 0) {
        addMsg(
          "bot",
          "응답 형식 오류(서버가 JSON이 아닌 본문을 반환했습니다).\n\n" + rawText.slice(0, 2000),
          true
        );
        chatMessages.pop();
        persistStore();
        renderSessionList();
      } else if (rawText && data.reply === undefined) {
        addMsg(
          "bot",
          "응답을 해석할 수 없습니다.\n\n" + rawText.slice(0, 2000),
          true
        );
        chatMessages.pop();
        persistStore();
        renderSessionList();
      } else {
        const reply = data.reply || "(빈 응답)";
        lastAssistantReply = reply;
        const meta = data.meta && typeof data.meta === "object" ? data.meta : {};
        const assistantMeta =
          typeof normalizeAssistantMeta === "function"
            ? normalizeAssistantMeta(meta, clientMs)
            : {
                model: meta.model,
                elapsed_ms: typeof meta.elapsed_ms === "number" ? meta.elapsed_ms : clientMs,
                usage: meta.usage,
              };
        var amsg = { role: "assistant", content: reply };
        if (assistantMeta.model) amsg.model = assistantMeta.model;
        if (typeof assistantMeta.elapsed_ms === "number") amsg.meta_elapsed_ms = assistantMeta.elapsed_ms;
        if (assistantMeta.usage) amsg.usage = assistantMeta.usage;
        chatMessages.push(amsg);
        var aidx = chatMessages.length - 1;
        addMsg("bot", reply, false, assistantMeta, { assistantIndex: aidx });
        persistStore();
        renderSessionList();
      }
    }
  } catch (e) {
    addMsg("bot", "네트워크 오류: " + e, true);
    chatMessages.pop();
    persistStore();
    renderSessionList();
  }
  sendBtn.disabled = false;
}

sendBtn.addEventListener("click", send);
inputEl.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    send();
  }
});

if (newChatBtn) newChatBtn.addEventListener("click", startNewChat);

(function initSessions() {
  sessionStore = ChatSessions.load();
  var active = ChatSessions.getActive(sessionStore);
  chatMessages = (active.messages || []).map(function (m) {
    if (m.role !== "assistant") return { role: m.role, content: m.content };
    var o = { role: m.role, content: m.content };
    if (m.model) o.model = m.model;
    if (typeof m.meta_elapsed_ms === "number") o.meta_elapsed_ms = m.meta_elapsed_ms;
    if (m.usage) o.usage = m.usage;
    if (typeof m.clarifySelected === "number") o.clarifySelected = m.clarifySelected;
    return o;
  });
  renderMessagesFromHistory(chatMessages);
  renderSessionList();
})();
