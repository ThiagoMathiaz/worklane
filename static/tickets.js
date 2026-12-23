// Tag cloud + highlight for the work order list.
(function () {
  var cloud = document.getElementById("tag-cloud");
  if (cloud && window.WL_TAGS) {
    cloud.innerHTML = window.WL_TAGS.map(function (t) {
      return '<a class="tag" href="/tickets?tag=' + encodeURIComponent(t) + '">' + t + "</a>";
    }).join(" ");
  }
  // Highlight search hits in titles.
  if (window.WL_Q) {
    var q = window.WL_Q;
    document.querySelectorAll("tbody a[href^='/tickets/']").forEach(function (a) {
      if (a.textContent.toLowerCase().indexOf(q.toLowerCase()) !== -1) {
        a.innerHTML = a.innerHTML.replace(
          new RegExp("(" + q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + ")", "gi"),
          "<strong>$1</strong>"
        );
      }
    });
  }
})();