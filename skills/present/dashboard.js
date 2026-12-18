/* Session dashboard controller. Served by dashboard.py on 127.0.0.1; every request carries the page's token.
   Picking a timeframe redraws from the helper's cache at once and asks for an automatic refresh when
   anything is stale (the helper declines over its cap); Refresh asks for a manual one. */
(function () {
  "use strict";

  var C = window.PresentCards;
  var TOKEN = document.currentScript.getAttribute("data-token");
  var WINDOWS = ["1h", "4h", "1d", "1w", "1m"];
  var LABELS = { "1h": "last hour", "4h": "last 4 hours", "1d": "last day", "1w": "last week", "1m": "last month" };
  var WINDOW_KEY = "present.dashWindow";
  var BUSY_POLL_MS = 5000, IDLE_POLL_MS = 60000, AGE_TICK_MS = 30000;
  var COMMAND = "/present:present dashboard";

  var select = document.getElementById("window");
  var status = document.getElementById("status");
  var boardBox = document.getElementById("board");
  var current = null, pane = null, timer = null, lastState = null, lastDrawn = "";

  function api(path, method) {
    var url = "/present-dashboard/" + path + (path.indexOf("?") < 0 ? "?" : "&") + "t=" + encodeURIComponent(TOKEN);
    return fetch(url, { method: method || "GET", cache: "no-store" }).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    });
  }

  function minutesAgo(at) {
    var min = Math.max(0, Math.round((Date.now() / 1000 - at) / 60));
    return min < 60 ? min + " min" : min < 48 * 60 ? Math.round(min / 60) + " h" : Math.round(min / 1440) + " d";
  }

  function setStatus(text, bad, withCopy) {
    status.replaceChildren(document.createTextNode(text));
    status.classList.toggle("bad", !!bad);
    if (withCopy) status.appendChild(C.copyButton(function () { return COMMAND; }));
  }

  function describe(state, refreshReason) {
    var job = state.job || {};
    if (job.running && job.window === state.window) {
      var n = state.stale_sessions;
      var counted = job.total ? " " + job.done + " of " + job.total : "";
      return [n ? n + " session" + (n === 1 ? "" : "s") + " changed, refreshing…" + counted : "Rebuilding loose threads…", false];
    }
    if (job.error && job.window === state.window) return ["Refresh failed: " + job.error, true];
    if (refreshReason === "over_cap" || (state.stale_sessions > 0 && !job.running)) {
      return [state.stale_sessions + " session" + (state.stale_sessions === 1 ? "" : "s") + " stale - Refresh", false];
    }
    if (state.threads_stale) return ["Loose threads out of date - Refresh", false];
    return ["up to date" + (state.summarized_at ? ", summaries " + minutesAgo(state.summarized_at) + " old" : ""), false];
  }

  function draw(state) {
    var shown = state.sessions.length;
    var summary = shown + " session" + (shown === 1 ? "" : "s") +
      (state.hidden_minor ? " · " + state.hidden_minor + " minor hidden" : "");
    var key = JSON.stringify([state.window, state.sessions, state.threads, state.hidden_minor]);
    if (key === lastDrawn) return;  // nothing new: keep scroll position and open tab
    lastDrawn = key;
    var board = { title: "Sessions, " + LABELS[state.window], summary: summary,
                  threads: state.threads, sessions: state.sessions };
    boardBox.replaceChildren(C.buildBoard(board, { pane: pane || "sessions", onPane: function (name) { pane = name; } }));
  }

  function schedule(state) {
    clearTimeout(timer);
    var busy = state && state.job && state.job.running;
    timer = setTimeout(load, busy ? BUSY_POLL_MS : IDLE_POLL_MS);
  }

  function load(refreshReason) {
    var w = current;
    return api("state?w=" + w).then(function (state) {
      if (w !== current) return state;  // the dropdown moved on while this was in flight
      lastState = state;
      draw(state);
      var d = describe(state, refreshReason);
      setStatus(d[0], d[1]);
      schedule(state);
      return state;
    }, function () {
      clearTimeout(timer);
      setStatus("Helper stopped: run " + COMMAND, true, true);
      return null;
    });
  }

  function refresh(auto) {
    return api("refresh?w=" + current + "&auto=" + (auto ? 1 : 0), "POST").then(function (r) {
      return load(r.reason);
    }, function () {
      setStatus("Helper stopped: run " + COMMAND, true, true);
    });
  }

  function choose(w) {
    current = w;
    select.value = w;
    C.storeSet(WINDOW_KEY, w);
    var url = new URL(location.href);
    url.searchParams.set("w", w);
    history.replaceState(null, "", url.toString());  // a reload keeps the pick
    lastDrawn = "";
    load().then(function (state) {
      if (state && !state.job.running && (state.stale_sessions > 0 || state.threads_stale)) refresh(true);
    });
  }

  select.addEventListener("change", function () { choose(select.value); });
  document.getElementById("refresh").addEventListener("click", function () { refresh(false); });
  setInterval(function () {
    var spans = document.querySelectorAll(".age[data-at]");
    for (var i = 0; i < spans.length; i++) C.setAge(spans[i], Number(spans[i].dataset.at));
    if (lastState && !lastState.job.running) setStatus.apply(null, describe(lastState));
  }, AGE_TICK_MS);

  var fromUrl = new URL(location.href).searchParams.get("w");
  var stored = C.storeGet(WINDOW_KEY);
  choose(WINDOWS.indexOf(fromUrl) >= 0 ? fromUrl : WINDOWS.indexOf(stored) >= 0 ? stored : "1d");
})();
