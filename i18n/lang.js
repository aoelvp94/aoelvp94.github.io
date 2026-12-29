// Site-wide language choice. Load in <head> without defer.
//
// In-place pages (<html data-i18n="inline">): the markup is English and this
// script swaps in Spanish.
//   data-es="..."            replaces the element's text
//   data-es-html="..."       replaces the element's inner HTML
//   data-es-aria-label, data-es-placeholder, data-es-title, data-es-alt,
//   data-es-content, data-es-href   replace that attribute
//   data-only="en|es"        shown only in that language
//
// Per-language pages (<html data-i18n="page">): the URL decides the language.
// data-es-url on an English default page forwards visitors who chose Spanish.
(function () {
  var KEY = "site-lang";
  var root = document.documentElement;
  var mode = root.getAttribute("data-i18n");
  var ATTRS = ["aria-label", "placeholder", "title", "alt", "content", "href"];
  var saved = new WeakMap();
  var current = "en";

  function read() {
    try {
      var v = localStorage.getItem(KEY);
      return v === "es" || v === "en" ? v : null;
    } catch (e) {
      return null;
    }
  }
  function write(lang) {
    try { localStorage.setItem(KEY, lang); } catch (e) {}
  }

  var pageLang = (root.lang || "en").toLowerCase().indexOf("es") === 0 ? "es" : "en";
  var esUrl = root.getAttribute("data-es-url");

  if (mode === "page") {
    current = pageLang;
    if (esUrl && read() === "es") {
      location.replace(esUrl + location.search + location.hash);
      return;
    }
    // Keep the rest of the site in the language being read here.
    write(pageLang);
  } else {
    current = read() || "en";
  }

  function remember(el) {
    var s = saved.get(el);
    if (!s) { s = { attrs: {} }; saved.set(el, s); }
    return s;
  }

  function apply(lang) {
    current = lang;
    var es = lang === "es";
    root.lang = es ? "es-AR" : "en";

    document.querySelectorAll("[data-es]").forEach(function (el) {
      var s = remember(el);
      if (s.text === undefined) s.text = el.textContent;
      el.textContent = es ? el.getAttribute("data-es") : s.text;
    });
    document.querySelectorAll("[data-es-html]").forEach(function (el) {
      var s = remember(el);
      if (s.html === undefined) s.html = el.innerHTML;
      el.innerHTML = es ? el.getAttribute("data-es-html") : s.html;
    });
    ATTRS.forEach(function (attr) {
      var key = "data-es-" + attr;
      document.querySelectorAll("[" + key + "]").forEach(function (el) {
        var s = remember(el);
        if (!(attr in s.attrs)) s.attrs[attr] = el.getAttribute(attr) || "";
        el.setAttribute(attr, es ? el.getAttribute(key) : s.attrs[attr]);
      });
    });
    document.querySelectorAll("[data-only]").forEach(function (el) {
      el.hidden = el.getAttribute("data-only") !== lang;
    });
    document.querySelectorAll("button[data-set-lang]").forEach(function (btn) {
      btn.setAttribute("aria-pressed", btn.getAttribute("data-set-lang") === lang ? "true" : "false");
    });
    document.querySelectorAll("[data-needs-js]").forEach(function (el) { el.hidden = false; });
    document.querySelectorAll(".lang-toggle").forEach(function (el) {
      el.setAttribute("aria-label", es ? "Idioma" : "Language");
    });
    document.dispatchEvent(new CustomEvent("site-lang-change", { detail: lang }));
  }

  document.addEventListener("click", function (event) {
    var target = event.target.closest && event.target.closest("[data-set-lang]");
    if (!target) return;
    var lang = target.getAttribute("data-set-lang");
    write(lang);
    if (mode !== "page" && lang !== current) apply(lang);
  });

  if (mode !== "page") {
    // Hide the body briefly so Spanish readers don't see a flash of English.
    if (current === "es") root.classList.add("lang-pending");
    document.addEventListener("DOMContentLoaded", function () {
      apply(current);
      root.classList.remove("lang-pending");
    });
    setTimeout(function () { root.classList.remove("lang-pending"); }, 3000);
  }

  // Back/forward cache: pick up a choice made on a later page.
  window.addEventListener("pageshow", function (event) {
    if (!event.persisted) return;
    var lang = read();
    if (!lang || lang === current) return;
    if (mode !== "page") { apply(lang); return; }
    var other = document.querySelector('a[data-set-lang="' + lang + '"]');
    if (other) location.replace(other.href);
  });

  window.siteLang = {
    get: function () { return current; }
  };
})();
