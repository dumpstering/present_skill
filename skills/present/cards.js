/* Board cards shared by present.py pages (page.js) and the session dashboard (dashboard.js): loose-thread
   and session cards, the two-tab board, reply ages, copy buttons and the toast. Loaded before either. */
(function () {
  "use strict";

  function storeGet(key) {
    try { return localStorage.getItem(key); } catch (e) { return null; }
  }
  function storeSet(key, value) {
    try { localStorage.setItem(key, value); } catch (e) { /* storage blocked */ }
  }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }

  var toastTimer = null;
  function toast(message) {
    var box = document.getElementById("toast");
    box.textContent = message;
    box.classList.add("on");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { box.classList.remove("on"); }, 1400);
  }

  function copyText(text) {
    function done() { toast("Copied. Paste it in the chat."); }
    function fallback() {
      var ta = el("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand("copy"); done(); } catch (e) { /* nothing more to try */ }
      ta.remove();
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, fallback);
    } else {
      fallback();
    }
  }

  function copyButton(getText) {
    var b = el("button", "copy", "Copy");
    b.type = "button";
    b.addEventListener("click", function () { copyText(getText()); });
    return b;
  }

  // ---------- reply age: "12 min ago", green, then amber, then red ----------
  var STALE_MIN = 15, SUPER_STALE_MIN = 120;

  // Replies stored before "at" existed have no age and show nothing.
  function setAge(node, at) {
    node.hidden = !at;
    if (!at) return;
    var min = Math.max(0, Math.floor((Date.now() / 1000 - at) / 60));
    node.textContent = min < 1 ? "just now" : min < 60 ? min + " min ago"
      : min < 48 * 60 ? Math.floor(min / 60) + " h ago" : Math.floor(min / 1440) + " d ago";
    node.className = "age " + (min >= SUPER_STALE_MIN ? "superstale" : min >= STALE_MIN ? "stale" : "fresh");
  }

  // ---------- loose threads: a board of cards with a sort toggle ----------
  var SORT_KEY = "present.threadSort";
  var SORTS = [["priority", "Priority"], ["effort", "Quick wins"], ["newest", "Newest"]];
  var RANK = { high: 0, medium: 1, low: 2, quick: 0, long: 2 };
  // Effort reads differently from priority, so "medium" never shows up twice on one card.
  var EFFORT_LABELS = { quick: "quick", medium: "one session", long: "multi-session" };

  function sortThreads(threads, by) {
    return threads.slice().sort(function (a, b) {
      var p = RANK[a.priority] - RANK[b.priority], e = RANK[a.effort] - RANK[b.effort], n = (b.at || 0) - (a.at || 0);
      return by === "effort" ? e || p || n : by === "newest" ? n || p || e : p || e || n;
    });
  }

  var STATUS_LABELS = { running: "running", waiting: "waiting on you", stopped: "ended early", done: "done" };

  function ageChip(at) {
    var age = el("span", "age");
    age.dataset.at = at || "";
    setAge(age, at);
    return age;
  }

  function lengthText(seconds) {
    var min = Math.round(seconds / 60);
    return min < 60 ? min + " min" : min < 48 * 60 ? Math.round(min / 60) + " h" : Math.round(min / 1440) + " d";
  }

  function nextStep(text) {
    var next = el("div", "tnext");
    next.append(el("code", "", text), copyButton(function () { return text; }));
    return next;
  }

  // goToSession is null when the thread names no session on this board.
  function threadCard(t, sessionTitle, goToSession) {
    var card = el("div", "thread p-" + t.priority), tags = el("div", "ttags");
    tags.append(el("span", "tag pri", t.priority), el("span", "tag", EFFORT_LABELS[t.effort] || t.effort));
    [t.project, t.source].filter(Boolean).forEach(function (x) { tags.appendChild(el("span", "tag", x)); });
    if (t.at) tags.appendChild(ageChip(t.at));
    card.append(tags, el("div", "ttitle", t.title));
    if (t.why) card.appendChild(el("div", "twhy", t.why));
    if (t.next) card.appendChild(nextStep(t.next));
    if (goToSession) {
      var from = el("button", "tfrom", "From: " + sessionTitle);
      from.type = "button";
      from.addEventListener("click", goToSession);
      card.appendChild(from);
    }
    return card;
  }

  function sessionCard(s, openThreads) {
    var card = el("div", "session st-" + s.status), tags = el("div", "ttags");
    card.dataset.session = s.session;
    tags.appendChild(el("span", "tag sstatus", STATUS_LABELS[s.status] || s.status));
    [s.project, s.source].filter(Boolean).forEach(function (x) { tags.appendChild(el("span", "tag", x)); });
    if (s.at) tags.appendChild(ageChip(s.at));
    if (s.started && s.at > s.started) tags.appendChild(el("span", "tag", "ran " + lengthText(s.at - s.started)));
    if (openThreads) tags.appendChild(el("span", "tag open", openThreads + " open"));
    if (s.pending) tags.appendChild(el("span", "tag pending", "not summarized yet"));
    card.append(tags, el("div", "stitle", s.title));
    if (s.summary) card.appendChild(el("div", "twhy", s.summary));
    else if (s.pending && s.latest_ask) card.appendChild(el("div", "twhy", "Latest ask: " + s.latest_ask));
    if ((s.topics || []).length) {
      var list = el("ul", "topics");
      s.topics.forEach(function (tp) {
        var li = el("li", "topic");
        li.append(el("span", "ttopic", tp.topic), el("span", "toutcome", tp.outcome));
        list.appendChild(li);
      });
      card.appendChild(list);
    }
    if (s.resume) card.appendChild(nextStep(s.resume));
    return card;
  }

  // Two views of one scan: what is still open, and what every session did (newest first).
  // opts.pane picks the starting tab; opts.onPane(name) hears tab changes (the dashboard redraws often).
  function buildBoard(board, opts) {
    opts = opts || {};
    var threads = board.threads || [], sessions = board.sessions || [], recap = board.mode === "recap";
    var box = el("div", "board"), tabs = el("div", "btabs");
    var threadPane = el("div", "bpane"), sessionPane = el("div", "bpane");
    var bar = el("div", "tsort"), list = el("div", "threads"), cards = el("div", "sessions");
    var by = storeGet(SORT_KEY) || "priority", byId = {}, openCount = {};
    sessions.forEach(function (s) { if (s.session) byId[s.session] = s; });
    threads.forEach(function (t) { if (t.session) openCount[t.session] = (openCount[t.session] || 0) + 1; });

    function showPane(name) {
      if (opts.onPane) opts.onPane(name);
      threadPane.hidden = name !== "threads";
      sessionPane.hidden = name !== "sessions";
      for (var i = 0; i < tabs.children.length; i++) tabs.children[i].classList.toggle("on", tabs.children[i].dataset.pane === name);
    }
    function goToSession(id) {
      showPane("sessions");
      var all = cards.querySelectorAll(".session");
      for (var i = 0; i < all.length; i++) all[i].classList.toggle("hl", all[i].dataset.session === id);
      var card = cards.querySelector(".session.hl");
      if (card) card.scrollIntoView({ block: "center", behavior: "smooth" });
    }
    function fill() {
      list.replaceChildren.apply(list, sortThreads(threads, by).map(function (t) {
        var s = t.session && byId[t.session];
        return threadCard(t, s && s.title, s ? function () { goToSession(t.session); } : null);
      }));
      for (var i = 0; i < bar.children.length; i++) bar.children[i].classList.toggle("on", bar.children[i].dataset.sort === by);
    }

    SORTS.forEach(function (s) {
      var b = el("button", "", s[1]);
      b.type = "button";
      b.dataset.sort = s[0];
      b.addEventListener("click", function () { by = s[0]; storeSet(SORT_KEY, by); fill(); });
      bar.appendChild(b);
    });
    [["threads", "Loose threads", threads.length], ["sessions", "Sessions", sessions.length]].forEach(function (p) {
      var b = el("button", "", p[1] + " ");
      b.type = "button";
      b.dataset.pane = p[0];
      b.appendChild(el("span", "n", String(p[2])));
      b.addEventListener("click", function () { showPane(p[0]); });
      tabs.appendChild(b);
    });

    box.appendChild(el("h1", "", board.title || (recap ? "Session recap" : "Loose threads")));
    if (board.summary) box.appendChild(el("p", "tsummary", board.summary));
    if (sessions.length && !recap) box.appendChild(tabs);
    if (!threads.length) threadPane.appendChild(el("p", "tsummary", "Nothing left open."));
    threadPane.append(bar, list);
    sessions.slice().sort(function (a, b) { return (b.at || 0) - (a.at || 0); }).forEach(function (s) {
      cards.appendChild(sessionCard(s, openCount[s.session] || 0));
    });
    if (recap && !sessions.length) sessionPane.appendChild(el("p", "tsummary", "No sessions in this window."));
    sessionPane.appendChild(cards);
    box.append(threadPane, sessionPane);
    fill();
    showPane(recap ? "sessions" : opts.pane || "threads");
    return box;
  }

  window.PresentCards = {
    storeGet: storeGet, storeSet: storeSet, el: el, toast: toast, copyText: copyText, copyButton: copyButton,
    setAge: setAge, ageChip: ageChip, sortThreads: sortThreads, threadCard: threadCard, sessionCard: sessionCard,
    buildBoard: buildBoard
  };
})();
