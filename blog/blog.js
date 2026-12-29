// Tag filtering and "show more" on the blog landing page.
// Without JavaScript every post is simply listed.
(function () {
  var sections = [];
  var wanted = new URLSearchParams(location.search).get("tag") || "";

  document.querySelectorAll(".browse").forEach(function (section) {
    var size = Number(section.dataset.pageSize) || 9;
    var limit = size;
    var items = Array.prototype.slice.call(section.querySelector(".feed").children);
    var filters = section.querySelector(".filters");
    var chips = filters ? Array.prototype.slice.call(filters.querySelectorAll("[data-filter]")) : [];
    var more = section.querySelector("[data-more]");
    var active = chips.some(function (c) { return c.dataset.filter === wanted; }) ? wanted : "";

    function matches(el) {
      return !active || el.dataset.tags.split(" ").indexOf(active) !== -1;
    }
    function render() {
      var shown = 0;
      items.forEach(function (item) {
        var ok = matches(item);
        if (ok) shown++;
        item.hidden = !ok || shown > limit;
        item.querySelectorAll(".series-parts .card").forEach(function (card) {
          card.hidden = !matches(card);
        });
      });
      more.hidden = shown <= limit;
      chips.forEach(function (c) { c.setAttribute("aria-pressed", String(c.dataset.filter === active)); });
    }
    function select(tag) {
      active = tag;
      limit = size;
      render();
      history.replaceState(null, "", tag ? "?tag=" + encodeURIComponent(tag) : location.pathname);
    }
    if (filters) {
      filters.hidden = false;
      chips.forEach(function (c) {
        c.addEventListener("click", function () { select(c.dataset.filter); });
      });
    }
    more.addEventListener("click", function () { limit += size; render(); });
    section.parentElement.querySelectorAll("a.tag").forEach(function (a) {
      a.addEventListener("click", function (event) {
        var tag = new URL(a.href).searchParams.get("tag");
        if (!chips.some(function (c) { return c.dataset.filter === tag; })) return;
        event.preventDefault();
        select(tag);
        section.scrollIntoView();
      });
    });
    render();
    sections.push({ el: section, select: select });
  });

  function visible() {
    return sections.filter(function (s) { return !s.el.parentElement.hidden; })[0];
  }
  window.addEventListener("load", function () {
    if (location.hash === "#browse" && visible()) visible().el.scrollIntoView();
  });
  var current = document.documentElement.lang;
  document.addEventListener("site-lang-change", function () {
    if (document.documentElement.lang === current) return;
    current = document.documentElement.lang;
    sections.forEach(function (s) { s.select(""); });
  });
})();
