/** localStorage 기반 채팅 세션 (서버 DB 없음) */
(function () {
  var STORAGE_KEY = "web_nat_chat_sessions_v1";
  var MAX_SESSIONS = 40;
  var MAX_TITLE_LEN = 56;

  function safeJsonParse(s, fallback) {
    try {
      return JSON.parse(s);
    } catch (e) {
      return fallback;
    }
  }

  function newId() {
    if (typeof crypto !== "undefined" && crypto.randomUUID) return crypto.randomUUID();
    return "s" + Date.now().toString(36) + Math.random().toString(36).slice(2, 10);
  }

  /** 목록용: 마크다운·줄바꿈 정리 후 첫 문장 우선, 길면 단어 경계에서 줄임 */
  function stripMarkdownLite(s) {
    return String(s)
      .replace(/\r\n/g, "\n")
      .replace(/```[\s\S]*?```/g, " ")
      .replace(/`([^`]*)`/g, "$1")
      .replace(/\*\*([^*]*)\*\*/g, "$1")
      .replace(/\*([^*]*)\*/g, "$1")
      .replace(/#{1,6}\s*/g, "")
      .replace(/\n+/g, " ");
  }

  function summarizeForTitle(raw) {
    var t = stripMarkdownLite(raw).replace(/\s+/g, " ").trim();
    if (!t) return "";
    if (t.length > MAX_TITLE_LEN) {
      var head = t.slice(0, Math.min(t.length, MAX_TITLE_LEN * 2));
      var se = head.search(/[.!?。…][\s\u00a0]/);
      if (se >= 8 && se <= MAX_TITLE_LEN + 24) {
        t = head.slice(0, se + 1).trim();
      }
    }
    if (t.length <= MAX_TITLE_LEN) return t;
    var slice = t.slice(0, MAX_TITLE_LEN);
    var sp = slice.lastIndexOf(" ");
    if (sp >= MAX_TITLE_LEN * 0.45) return slice.slice(0, sp) + "…";
    return slice + "…";
  }

  function titleFromMessages(messages) {
    if (!messages || !messages.length) return "새 채팅";
    var u = null;
    for (var i = 0; i < messages.length; i++) {
      if (messages[i].role === "user" && messages[i].content) {
        u = messages[i].content;
        break;
      }
    }
    if (!u) return "새 채팅";
    var t = summarizeForTitle(u);
    return t || "새 채팅";
  }

  function prune(store) {
    if (!store.sessions || store.sessions.length <= MAX_SESSIONS) return;
    store.sessions.sort(function (a, b) {
      return (a.updatedAt || 0) - (b.updatedAt || 0);
    });
    while (store.sessions.length > MAX_SESSIONS) {
      var removed = store.sessions.shift();
      if (removed && removed.id === store.activeId && store.sessions.length) {
        store.activeId = store.sessions[store.sessions.length - 1].id;
      }
    }
  }

  window.ChatSessions = {
    MAX_TITLE_LEN: MAX_TITLE_LEN,

    load: function () {
      var raw = localStorage.getItem(STORAGE_KEY);
      var data = raw ? safeJsonParse(raw, null) : null;
      if (!data || data.v !== 1 || !Array.isArray(data.sessions)) {
        var id = newId();
        return {
          v: 1,
          activeId: id,
          sessions: [{ id: id, title: "새 채팅", updatedAt: Date.now(), messages: [] }],
        };
      }
      if (!data.sessions.length) {
        var nid = newId();
        data.activeId = nid;
        data.sessions = [{ id: nid, title: "새 채팅", updatedAt: Date.now(), messages: [] }];
      }
      var found = data.sessions.some(function (s) {
        return s.id === data.activeId;
      });
      if (!found) data.activeId = data.sessions[0].id;
      data.sessions.forEach(function (s) {
        if (!Array.isArray(s.messages)) s.messages = [];
        s.title = titleFromMessages(s.messages);
      });
      return data;
    },

    save: function (store) {
      try {
        prune(store);
        localStorage.setItem(STORAGE_KEY, JSON.stringify(store));
      } catch (e) {
        console.warn("ChatSessions.save failed", e);
        try {
          store.sessions = store.sessions.slice(-10);
          localStorage.setItem(STORAGE_KEY, JSON.stringify(store));
        } catch (e2) {
          alert("브라우저 저장 공간이 부족합니다. 오래된 대화를 지우거나 사이트 데이터를 정리해 주세요.");
        }
      }
    },

    newId: newId,

    createSession: function (store) {
      var id = newId();
      var now = Date.now();
      store.sessions.push({ id: id, title: "새 채팅", updatedAt: now, messages: [] });
      store.activeId = id;
      return id;
    },

    getActive: function (store) {
      var id = store.activeId;
      for (var i = 0; i < store.sessions.length; i++) {
        if (store.sessions[i].id === id) return store.sessions[i];
      }
      return store.sessions[0];
    },

    syncActiveMessages: function (store, messages) {
      var s = window.ChatSessions.getActive(store);
      if (!s) return;
      s.messages = messages.map(function (m) {
        var o = { role: m.role, content: m.content };
        if (m.role === "assistant") {
          if (m.model) o.model = m.model;
          if (typeof m.meta_elapsed_ms === "number") o.meta_elapsed_ms = m.meta_elapsed_ms;
          if (m.usage && typeof m.usage === "object") o.usage = m.usage;
          if (typeof m.clarifySelected === "number") o.clarifySelected = m.clarifySelected;
        }
        return o;
      });
      s.title = titleFromMessages(s.messages);
      s.updatedAt = Date.now();
    },

    sortedForList: function (store) {
      return store.sessions
        .slice()
        .sort(function (a, b) {
          return (b.updatedAt || 0) - (a.updatedAt || 0);
        });
    },
  };
})();
