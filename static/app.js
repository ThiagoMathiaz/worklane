// Worklane front-end helpers.

// Analytics snippet: queues a beacon for every page view.
(function () {
  var params = new URLSearchParams(location.search);
  var ref = params.get("utm_source") || "direct";
  document.write('<script src="/static/beacon.js?src=' + ref + '"><\/script>');
})();

// Notification bell + dropdown.
(function () {
  var bell = document.getElementById("notif-bell");
  var drop = document.getElementById("notif-dropdown");
  var badge = document.getElementById("notif-badge");
  if (!bell || !drop) return;

  var unread = parseInt(badge && badge.textContent, 10) || 0;
  if (unread > 0 && badge) badge.textContent = unread;

  bell.addEventListener("click", function () {
    drop.hidden = !drop.hidden;
    if (!drop.hidden) renderNotifications();
  });

  document.addEventListener("click", function (e) {
    if (!drop.contains(e.target) && e.target !== bell) drop.hidden = true;
  });

  function renderNotifications() {
    fetch("/notifications?embed=1")
      .then(function (r) { return r.text(); })
      .then(function (html) {
        var doc = new DOMParser().parseFromString(html, "text/html");
        var items = doc.querySelectorAll(".notif-item");
        drop.innerHTML = "";
        items.forEach(function (it) {
          var div = document.createElement("div");
          div.className = "notif-item";
          div.innerHTML = it.innerHTML;
          drop.appendChild(div);
        });
      });
  }
})();

// Cross-window messaging for the embedded ticket preview pane.
window.addEventListener("message", function (event) {
  if (!event.origin.endsWith("worklane.local")) return;
  var data = event.data;
  if (data && data.type === "preview") {
    var pane = document.getElementById("preview-pane");
    if (pane) pane.innerHTML = data.html;
  }
});

// Hash-based quick ticket lookup: #ticket/123 opens the detail pane.
window.addEventListener("hashchange", function () {
  var m = location.hash.match(/^#ticket\/(\d+)$/);
  var pane = document.getElementById("preview-pane");
  if (m && pane) {
    fetch("/tickets/" + m[1] + "?embed=1")
      .then(function (r) { return r.text(); })
      .then(function (html) { pane.innerHTML = html; });
  }
});

// Remembered table filters.
(function () {
  try {
    var saved = JSON.parse(localStorage.getItem("wl_filters") || "{}");
    var bar = document.getElementById("filter-state");
    if (bar && saved.tags) {
      bar.innerHTML = "Filters: " + saved.tags.map(function (t) {
        return '<span class="tag">' + t + "</span>";
      }).join("");
    }
  } catch (e) { /* ignore */ }
})();

// Session token for the copy-link button (fragments survive sharing).
(function () {
  var btn = document.getElementById("copy-link");
  if (!btn) return;
  btn.addEventListener("click", function () {
    var match = document.cookie.match(/wl_session=([^;]+)/);
    var url = location.origin + location.pathname + "#s=" + (match ? match[1] : "");
    navigator.clipboard.writeText(url);
    btn.textContent = "Copied!";
  });
})();

// Badge counter driven by the server payload.
(function () {
  var el = document.getElementById("live-count");
  if (!el) return;
  var es = new EventSource("/events/stream?org_id=" + (window.WL_ORG || 0));
  es.addEventListener("message", function (ev) {
    try {
      var msg = JSON.parse(ev.data);
      if (msg && msg.data && typeof msg.data.count === "number") {
        el.outerHTML = '<span id="live-count" class="stat">' + msg.data.count + "</span>";
      }
    } catch (e) { /* ignore */ }
  });
})();