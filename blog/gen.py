#!/usr/bin/env python3
"""Build the static blog from Markdown files in blog/posts/.

    python3 blog/gen.py                 # writes _site/blog
    python3 blog/gen.py --drafts        # include drafts, for local preview
    python3 blog/gen.py --include-drafts  # alias of --drafts
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import math
import re
import shutil
import sys
import unicodedata
from dataclasses import dataclass, field
from email.utils import format_datetime
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

import markdown
import yaml

ROOT = Path(__file__).resolve().parent
SITE = "https://aoelvp94.github.io"
AUTHOR = "Aldo Escobar"
LANGS = ("en", "es")
FIELDS = {"title", "date", "lang", "tags", "series", "series_order", "translation", "excerpt", "draft", "slug"}
RESERVED = {"archive", "images", "static"}
PAGE_SIZE = 9
WORDS_PER_MINUTE = 220

MONTHS = {
    "en": "January February March April May June July August September October November December".split(),
    "es": "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split(),
}

T = {
    "en": {
        "html_lang": "en",
        "travel": "Travel",
        "lang_label": "Language",
        "kicker": "The blog",
        "hero": "Notes from the road and the data stack",
        "intro": "Notes, thoughts, and things I've picked up along the way. Data engineering, travel, and whatever else comes up.",
        "posts": ("post", "posts"),
        "series_n": ("series", "series"),
        "parts": ("part", "parts"),
        "latest": "Latest post",
        "read": "Read the post",
        "read_time": "{n} min read",
        "browse": "Browse posts",
        "all": "All",
        "filter": "Filter by tag",
        "more": "Show more posts",
        "series": "Series",
        "part": "Part {n}",
        "part_of": "Part {n} of {total}",
        "start": "Start with part 1",
        "archive": "Archive",
        "archive_all": "See the full archive",
        "feed": "RSS feed",
        "empty": "No posts published yet.",
        "back": "← Back to blog",
        "switch": "Read in English",
        "this": "this post",
        "prev": "← Previous in series",
        "next": "Next in series →",
        "older": "← Older post",
        "newer": "Newer post →",
        "all_posts": "All posts",
        "nav": "More posts",
        "draft": "Draft",
        "feed_file": "feed.xml",
    },
    "es": {
        "html_lang": "es-AR",
        "travel": "Viajes",
        "lang_label": "Idioma",
        "kicker": "El blog",
        "hero": "Notas del camino y del mundo de los datos",
        "intro": "Notas, reflexiones y apuntes del camino. Data engineering, viajes y lo que venga.",
        "posts": ("nota", "notas"),
        "series_n": ("serie", "series"),
        "parts": ("parte", "partes"),
        "latest": "Última nota",
        "read": "Leer la nota",
        "read_time": "{n} min de lectura",
        "browse": "Explorar notas",
        "all": "Todas",
        "filter": "Filtrar por tema",
        "more": "Ver más notas",
        "series": "Serie",
        "part": "Parte {n}",
        "part_of": "Parte {n} de {total}",
        "start": "Empezar por la parte 1",
        "archive": "Archivo",
        "archive_all": "Ver el archivo completo",
        "feed": "Feed RSS",
        "empty": "Todavía no hay posts publicados.",
        "back": "← Volver al blog",
        "switch": "Leer en español",
        "this": "esta nota",
        "prev": "← Anterior en la serie",
        "next": "Siguiente en la serie →",
        "older": "← Nota anterior",
        "newer": "Nota siguiente →",
        "all_posts": "Todas las notas",
        "nav": "Más notas",
        "draft": "Borrador",
        "feed_file": "feed-es.xml",
    },
}


class BuildError(Exception):
    pass


def esc(value) -> str:
    return html.escape(str(value), quote=True)


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def count(n: int, lang: str, key: str) -> str:
    one, many = T[lang][key]
    return f"{n} {one if n == 1 else many}"


def fmt_date(d: dt.date, lang: str) -> str:
    month = MONTHS[lang][d.month - 1]
    return f"{month} {d.day}, {d.year}" if lang == "en" else f"{d.day} de {month}, {d.year}"


def plain(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", fragment)).split())


@dataclass(eq=False)
class Post:
    source: Path
    slug: str
    title: str
    date: dt.date
    lang: str
    tags: list
    series: str | None
    series_order: float | None
    translation: str | None
    excerpt: str
    draft: bool
    body: str
    minutes: int
    series_title: str = ""
    series_desc: str = ""
    parts: list = field(default_factory=list)
    other: "Post | None" = None

    @property
    def url(self) -> str:
        return f"/blog/{self.slug}/"

    @property
    def part(self) -> int:
        return self.parts.index(self) + 1


# ---------- Markdown ----------

def chart_html(spec_text: str, source: Path) -> str:
    try:
        spec = yaml.safe_load(spec_text)
        bars = spec["bars"]
        top = float(spec.get("max") or max(float(b["value"]) for b in bars))
        colors = {"blue": "", "gray": " bar-fill-alt", "green": " bar-fill-ok"}
        rows = []
        for b in bars:
            pct = max(0.0, min(100.0, float(b["value"]) / top * 100))
            cls = colors[b.get("color", "blue")]
            rows.append(
                f'<div class="bar-row"><span class="bar-label">{esc(b["label"])}</span>'
                f'<div class="bar-track"><div class="bar-fill{cls}" style="width:{pct:.1f}%"></div></div></div>'
            )
        title = esc(spec["title"])
    except Exception as e:
        raise BuildError(f"{source.name}: invalid chart block ({e!r})")
    note = f'<p class="chart-note">{esc(spec["note"])}</p>' if spec.get("note") else ""
    return f'<figure class="stat-chart" aria-label="{title}"><figcaption>{title}</figcaption>{"".join(rows)}{note}</figure>'


def render_markdown(text: str, source: Path) -> str:
    md = markdown.Markdown(
        extensions=["tables", "fenced_code", "sane_lists", "footnotes", "toc", "attr_list"],
        extension_configs={"toc": {"slugify": lambda v, sep: slugify(v)}},
        output_format="html5",
    )
    out = md.convert(text)
    out = re.sub(
        r'<pre><code class="language-chart">(.*?)</code></pre>',
        lambda m: chart_html(html.unescape(m.group(1)), source),
        out,
        flags=re.S,
    )
    out = re.sub(r"<table>.*?</table>", lambda m: f'<div class="table-wrap">{m.group(0)}</div>', out, flags=re.S)
    out = re.sub(r'src="(?:\./)?images/', 'src="/blog/images/', out)
    return out


def auto_excerpt(body: str, limit: int = 200) -> str:
    m = re.search(r"<p>(.*?)</p>", body, flags=re.S)
    text = plain(m.group(1) if m else body)
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:.") + "…"


def load_post(path: Path, series_cfg: dict) -> Post:
    def fail(msg):
        raise BuildError(f"{path.name}: {msg}")

    raw = path.read_text(encoding="utf-8").lstrip("﻿")
    m = re.match(r"---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)(.*)", raw, flags=re.S)
    if not m:
        fail("missing frontmatter (a block between two '---' lines at the top)")
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError as e:
        fail(f"invalid frontmatter: {e}")
    if not isinstance(meta, dict):
        fail("frontmatter must be a set of 'key: value' lines")
    unknown = set(meta) - FIELDS
    if unknown:
        fail(f"unknown frontmatter field(s): {', '.join(sorted(map(str, unknown)))}")
    for key in ("title", "date", "lang"):
        if not meta.get(key):
            fail(f"'{key}' is required")
    date = meta["date"]
    if isinstance(date, dt.datetime):
        date = date.date()
    elif isinstance(date, str):
        try:
            date = dt.date.fromisoformat(date)
        except ValueError:
            fail("'date' must look like 2027-01-31")
    if not isinstance(date, dt.date):
        fail("'date' must look like 2027-01-31")
    lang = meta["lang"]
    if lang not in LANGS:
        fail("'lang' must be en or es")
    draft = meta.get("draft") or False
    if not isinstance(draft, bool):
        fail("'draft' must be true or false")
    tags = meta.get("tags") or []
    if isinstance(tags, str):
        tags = [t for t in tags.split(",")]
    tags = [str(t).strip() for t in tags if str(t).strip()]
    order = meta.get("series_order")
    if order is not None and not isinstance(order, (int, float)):
        fail("'series_order' must be a number")
    slug = slugify(meta.get("slug") or re.sub(r"^\d{4}-\d{2}-\d{2}-", "", path.stem))
    if not slug or slug in RESERVED:
        fail(f"'{slug}' can't be used as a URL; rename the file or set 'slug'")

    body = render_markdown(m.group(2), path)
    words = len(plain(body).split())
    series = str(meta["series"]).strip() if meta.get("series") else None
    post = Post(
        source=path,
        slug=slug,
        title=str(meta["title"]).strip(),
        date=date,
        lang=lang,
        tags=tags,
        series=slugify(series) if series else None,
        series_order=order,
        translation=str(meta["translation"]) if meta.get("translation") else None,
        excerpt=" ".join(str(meta.get("excerpt") or "").split()) or auto_excerpt(body),
        draft=draft,
        body=body,
        minutes=max(1, math.ceil(words / WORDS_PER_MINUTE)),
    )
    if series:
        cfg = (series_cfg.get(series) or {}).get(lang) or {}
        post.series_title = cfg.get("title") or series
        post.series_desc = cfg.get("description") or ""
    return post


def newest_first(p: Post):
    # Same-day posts in one series: later parts count as newer.
    return (-p.date.toordinal(), -(p.series_order or 0), p.slug)


def load_all(posts_dir: Path, series_cfg: dict, drafts: bool) -> list:
    everything = [load_post(f, series_cfg) for f in sorted(posts_dir.glob("*.md")) if not f.name.startswith("_")]
    seen, pairs = {}, {}
    for p in everything:
        if p.slug in seen:
            raise BuildError(f"{p.source.name} and {seen[p.slug].source.name} share the URL {p.url}")
        seen[p.slug] = p
        if p.translation:
            key = (p.translation, p.lang)
            if key in pairs:
                raise BuildError(f"{p.source.name} and {pairs[key].source.name} share translation '{p.translation}' and lang '{p.lang}'")
            pairs[key] = p

    posts = sorted((p for p in everything if drafts or not p.draft), key=newest_first)
    live = {p.slug for p in posts}
    by_file = {p.source.name: p for p in everything}

    groups = {}
    for p in posts:
        if p.translation:
            other = pairs.get((p.translation, "es" if p.lang == "en" else "en"))
            p.other = other if other in posts else None
        if p.series:
            groups.setdefault((p.series, p.lang), []).append(p)
    for parts in groups.values():
        parts.sort(key=lambda p: (p.series_order is None, p.series_order or 0, p.date, p.slug))
        for p in parts:
            p.parts = parts

    for p in posts:
        def fix(m, p=p):
            href = html.unescape(m.group(1))
            md_link = re.fullmatch(r"(?:\./)?([^/:#?]+\.md)(#.*)?", href)
            if md_link:
                target = by_file.get(md_link.group(1))
                if not target:
                    raise BuildError(f"{p.source.name}: broken link to {href}")
                slug, frag = target.slug, md_link.group(2) or ""
            else:
                site_link = re.fullmatch(rf"(?:{re.escape(SITE)})?/blog/([a-z0-9-]+)/?(#.*)?", href)
                if not site_link or site_link.group(1) in RESERVED:
                    return m.group(0)
                slug, frag = site_link.group(1), site_link.group(2) or ""
                if slug not in seen:
                    raise BuildError(f"{p.source.name}: broken link to {href}")
            if slug not in live:
                print(f"warning: {p.source.name} links to draft '{slug}'", file=sys.stderr)
            return f'href="/blog/{slug}/{esc(frag)}"'

        p.body = re.sub(r'href="([^"]+)"', fix, p.body)
    return posts


# ---------- HTML ----------

def both(en: str, es: str, tag: str = "span") -> str:
    return f'<{tag} data-only="en">{en}</{tag}><{tag} data-only="es" lang="es-AR" hidden>{es}</{tag}>'


def page(title: str, desc: str, content: str, post: Post | None = None, title_es: str | None = None) -> str:
    feeds = "".join(
        f'\n  <link rel="alternate" type="application/rss+xml" title="{AUTHOR} ({l})" href="/blog/{T[l]["feed_file"]}">'
        for l in LANGS
    )
    if post:
        t = T[post.lang]
        root = f'<html lang="{t["html_lang"]}" data-i18n="page">'
        title_tag = f"<title>{esc(title)}</title>"
        desc_tag = f'<meta name="description" content="{esc(desc)}">'
        extra = f'\n  <link rel="canonical" href="{SITE}{post.url}">\n  <meta property="og:url" content="{SITE}{post.url}">'
        if post.other:
            for p in (post, post.other):
                extra += f'\n  <link rel="alternate" hreflang="{p.lang}" href="{SITE}{p.url}">'
        opts = ""
        for l, name in (("en", "English"), ("es", "Español")):
            href = "./" if l == post.lang else (post.other.url if post.other else "/blog/")
            cur = ' aria-current="true"' if l == post.lang else ""
            opts += f'<a href="{href}" hreflang="{l}" lang="{l}" title="{name}" data-set-lang="{l}"{cur}>{l.upper()}</a>'
        toggle = f'<span class="lang-toggle" role="group" aria-label="{t["lang_label"]}">{opts}</span>'
        arg = "/argentina/es/" if post.lang == "es" else "/argentina/"
        links = f'<a href="/travel/">{t["travel"]}</a>\n      <a href="{arg}">Argentina</a>'
        og_type = "article"
    else:
        root = '<html lang="en" data-i18n="inline">'
        title_tag = f'<title data-es="{esc(title_es or title)}">{esc(title)}</title>'
        desc_tag = f'<meta name="description" content="{esc(desc)}" data-es-content="{esc(T["es"]["intro"])}">'
        extra = ""
        toggle = (
            '<span class="lang-toggle" role="group" aria-label="Language" data-needs-js hidden>'
            '<button type="button" data-set-lang="en" lang="en" title="English" aria-pressed="true">EN</button>'
            '<button type="button" data-set-lang="es" lang="es" title="Español" aria-pressed="false">ES</button></span>'
        )
        links = '<a href="/travel/" data-es="Viajes">Travel</a>\n      <a href="/argentina/" data-es-href="/argentina/es/">Argentina</a>'
        og_type = "website"
    return f"""<!DOCTYPE html>
{root}
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  {title_tag}
  {desc_tag}
  <meta property="og:type" content="{og_type}">
  <meta property="og:title" content="{esc(title)}">
  <meta property="og:description" content="{esc(desc)}">{extra}{feeds}
  <link rel="stylesheet" href="/blog/blog.css">
  <link rel="stylesheet" href="/i18n/lang.css">
  <script src="/i18n/lang.js"></script>
  <script src="/blog/blog.js" defer></script>
</head>
<body>
  <header class="site">
    <strong><a href="/">{AUTHOR}</a></strong>
    <nav>
      <a href="/">CV</a>
      {links}
      <a href="/blog/" class="active">Blog</a>
      <a href="https://github.com/aoelvp94">GitHub</a>
      {toggle}
    </nav>
  </header>
{content}
  <footer class="site">
    <span>© {AUTHOR}</span>
    <span class="footer-links">{footer_links(post.lang if post else None)}</span>
  </footer>
</body>
</html>
"""


def footer_links(lang):
    def one(l):
        return f'<a href="/blog/archive/">{T[l]["archive"]}</a><a href="/blog/{T[l]["feed_file"]}">RSS</a>'
    return one(lang) if lang else both(one("en"), one("es"))


def meta_line(p: Post) -> str:
    t = T[p.lang]
    draft = f'<span class="draft">{t["draft"]}</span>' if p.draft else ""
    return (
        f'<div class="meta">{draft}<time datetime="{p.date.isoformat()}">{fmt_date(p.date, p.lang)}</time>'
        f'<span class="dot" aria-hidden="true">·</span><span>{t["read_time"].format(n=p.minutes)}</span></div>'
    )


def tag_list(p: Post, linkable=()) -> str:
    if not p.tags:
        return ""
    items = "".join(
        f'<li><a class="tag" href="/blog/?tag={slugify(t)}#browse">{esc(t)}</a></li>' if slugify(t) in linkable
        else f'<li><span class="tag">{esc(t)}</span></li>'
        for t in p.tags
    )
    return f'<ul class="tags">{items}</ul>'


def tag_attr(posts) -> str:
    return " ".join(sorted({slugify(t) for p in posts for t in p.tags}))


def card(p: Post, level: str = "h3") -> str:
    part = f'<div class="part">{T[p.lang]["part"].format(n=p.part)}</div>' if p.series else ""
    return f"""<article class="card" data-tags="{tag_attr([p])}">
  {part}<{level}><a href="{p.url}">{esc(p.title)}</a></{level}>
  {meta_line(p)}
  <p class="excerpt">{esc(p.excerpt)}</p>
  {tag_list(p)}
</article>"""


def featured_post(posts: list) -> Post:
    top = posts[0]
    if top.series:
        # When several parts came out the same day, lead with the earliest one.
        return next(p for p in top.parts if p.date == top.date)
    return top


def featured(p: Post, linkable) -> str:
    t = T[p.lang]
    context = ""
    if p.series:
        context = f'<p class="context">{esc(p.series_title)} · {t["part_of"].format(n=p.part, total=len(p.parts))}</p>'
    return f"""<section class="featured" aria-labelledby="featured-{p.lang}">
  <div class="featured-body">
    <div class="eyebrow">{t["latest"]}</div>
    <h2 id="featured-{p.lang}"><a href="{p.url}">{esc(p.title)}</a></h2>
    {context}
    <p class="excerpt">{esc(p.excerpt)}</p>
    {meta_line(p)}
    {tag_list(p, linkable)}
    <a class="button" href="{p.url}">{t["read"]} <span aria-hidden="true">→</span></a>
  </div>
  <div class="featured-art" aria-hidden="true"><span>{p.date.day:02d}</span><small>{MONTHS[p.lang][p.date.month - 1]} {p.date.year}</small></div>
</section>"""


def series_group(parts: list) -> str:
    first = parts[0]
    t = T[first.lang]
    desc = f'<p class="series-desc">{esc(first.series_desc)}</p>' if first.series_desc else ""
    total = sum(p.minutes for p in parts)
    return f"""<section class="series-group" data-tags="{tag_attr(parts)}" aria-labelledby="series-{first.lang}-{first.series}">
  <div class="series-head">
    <div>
      <div class="eyebrow">{t["series"]} · {count(len(parts), first.lang, "parts")} · {t["read_time"].format(n=total)}</div>
      <h3 id="series-{first.lang}-{first.series}">{esc(first.series_title)}</h3>
      {desc}
    </div>
    <a class="button ghost" href="{first.url}">{t["start"]} <span aria-hidden="true">→</span></a>
  </div>
  <div class="series-parts">
{chr(10).join(card(p, "h4") for p in parts)}
  </div>
</section>"""


def landing(posts: list, lang: str) -> str:
    t = T[lang]
    series_count = len({p.series for p in posts if p.series})
    stats = f'<li>{count(len(posts), lang, "posts")}</li>'
    if series_count:
        stats += f'<li>{count(series_count, lang, "series_n")}</li>'
    out = f"""<section class="hero">
  <div class="eyebrow">{t["kicker"]}</div>
  <h1>{t["hero"]}</h1>
  <p class="intro">{t["intro"]}</p>
  <ul class="hero-meta">{stats}<li><a href="/blog/archive/">{t["archive"]}</a></li><li><a href="/blog/{t["feed_file"]}">{t["feed"]}</a></li></ul>
</section>"""
    if not posts:
        return out + f'\n<p class="empty">{t["empty"]}</p>'

    lead = featured_post(posts)
    items, listed, done = [], [], set()
    for p in posts:
        if p.series:
            if p.series in done:
                continue
            done.add(p.series)
            items.append(series_group(p.parts))
            listed += p.parts
        elif p is not lead:
            items.append(card(p))
            listed.append(p)
    out += "\n" + featured(lead, set(tag_attr(listed).split()))
    if not items:
        return out

    tags = {}
    for p in listed:
        for tag in p.tags:
            name, n = tags.get(slugify(tag), (tag, 0))
            tags[slugify(tag)] = (name, n + 1)
    filters = ""
    if tags:
        chips = "".join(
            f'<button type="button" class="chip" data-filter="{k}" aria-pressed="false">{esc(name)} <span>{n}</span></button>'
            for k, (name, n) in sorted(tags.items(), key=lambda kv: (-kv[1][1], kv[0]))
        )
        filters = (
            f'<div class="filters" role="group" aria-label="{t["filter"]}" hidden>'
            f'<button type="button" class="chip" data-filter="" aria-pressed="true">{t["all"]}</button>{chips}</div>'
        )
    return out + f"""
<section class="browse" data-page-size="{PAGE_SIZE}" aria-labelledby="browse-{lang}">
  <div class="section-head">
    <h2 id="browse-{lang}">{t["browse"]}</h2>
    <a href="/blog/archive/">{t["archive_all"]} →</a>
  </div>
  {filters}
  <div class="feed">
{chr(10).join(items)}
  </div>
  <div class="more"><button type="button" class="button ghost" data-more hidden>{t["more"]}</button></div>
</section>"""


def archive(posts: list, lang: str) -> str:
    t = T[lang]
    out = f'<a href="/blog/" class="back">{t["back"]}</a>\n<h1>{t["archive"]}</h1>\n<p class="intro">{count(len(posts), lang, "posts")}</p>'
    if not posts:
        return out + f'<p class="empty">{t["empty"]}</p>'
    for year in sorted({p.date.year for p in posts}, reverse=True):
        rows = ""
        for p in (p for p in posts if p.date.year == year):
            series = f'<span class="archive-series">{esc(p.series_title)} · {t["part"].format(n=p.part)}</span>' if p.series else ""
            rows += (
                f'<li><time datetime="{p.date.isoformat()}">{fmt_date(p.date, lang)}</time>'
                f'<div><a href="{p.url}">{esc(p.title)}</a>{series}</div>'
                f'<span class="archive-time">{t["read_time"].format(n=p.minutes)}</span></li>'
            )
        out += f'\n<section class="archive-year"><h2>{year}</h2><ol>{rows}</ol></section>'
    return out


def post_page(p: Post, posts: list) -> str:
    t = T[p.lang]
    lead = featured_post(posts)
    linkable = set(tag_attr(q for q in posts if q.series or q is not lead).split())
    switch = ""
    if p.other:
        o = p.other.lang
        switch = f'<a href="{p.other.url}" class="lang-switch" hreflang="{o}" lang="{o}" data-set-lang="{o}">{T[o]["switch"]}</a>'

    box = ""
    if p.series:
        rows = "".join(
            f'<li aria-current="page"><strong>{esc(q.title)}</strong> <em>({t["this"]})</em></li>' if q is p
            else f'<li><a href="{q.url}">{esc(q.title)}</a></li>'
            for q in p.parts
        )
        box = (
            f'<aside class="series-box" aria-label="{esc(p.series_title)}">'
            f'<p><strong>{t["series"]}: {esc(p.series_title)}</strong></p><ol>{rows}</ol></aside>'
        )
        seq, i, prev_l, next_l = p.parts, p.part - 1, t["prev"], t["next"]
    else:
        seq = posts[::-1]
        i, prev_l, next_l = seq.index(p), t["older"], t["newer"]

    def nav(cls, label, target):
        if target:
            return f'<a href="{target.url}" class="{cls}"><span class="nav-label">{label}</span><span class="nav-title">{esc(target.title)}</span></a>'
        return f'<a href="/blog/" class="{cls}"><span class="nav-label">{t["all_posts"]}</span><span class="nav-title">Blog</span></a>'

    prev = seq[i - 1] if i > 0 else None
    nxt = seq[i + 1] if i + 1 < len(seq) else None
    content = f"""  <article class="post">
    <div class="top-bar"><a href="/blog/" class="back">{t["back"]}</a>{switch}</div>
    {meta_line(p)}
    <h1>{esc(p.title)}</h1>
    {tag_list(p, linkable)}
    {box}
    <div class="content">
{p.body}
    </div>
    <nav class="series-nav" aria-label="{t["nav"]}">{nav("nav-prev", prev_l, prev)}{nav("nav-next", next_l, nxt)}</nav>
  </article>"""
    return page(f"{p.title} — {AUTHOR}", p.excerpt, content, post=p)


def bilingual(render, by_lang, fallback: str = "") -> str:
    return (
        '  <main class="wrap">\n'
        f'<div class="lang-panel" id="panel-en" lang="en" data-only="en">\n{render(by_lang["en"], "en")}\n</div>\n'
        f'<div class="lang-panel" id="panel-es" lang="es-AR" data-only="es" hidden>\n{render(by_lang["es"], "es")}\n</div>\n'
        f"{fallback}  </main>"
    )


def rss(posts: list, lang: str) -> str:
    x = xml_escape
    items = ""
    for p in posts[:20]:
        when = format_datetime(dt.datetime(p.date.year, p.date.month, p.date.day, 12, tzinfo=dt.timezone.utc))
        cats = "".join(f"<category>{x(c)}</category>" for c in p.tags)
        items += (
            f"<item><title>{x(p.title)}</title><link>{SITE}{p.url}</link><guid>{SITE}{p.url}</guid>"
            f"<pubDate>{when}</pubDate><description>{x(p.excerpt)}</description>{cats}</item>\n"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel>\n'
        f"<title>Blog — {AUTHOR}</title><link>{SITE}/blog/</link><description>{x(T[lang]['intro'])}</description>"
        f'<language>{T[lang]["html_lang"]}</language>'
        f'<atom:link href="{SITE}/blog/{T[lang]["feed_file"]}" rel="self" type="application/rss+xml"/>\n'
        f"{items}</channel></rss>\n"
    )


def build(out: Path, posts_dir: Path, drafts: bool) -> int:
    cfg_file = ROOT / "series.yml"
    cfg = (yaml.safe_load(cfg_file.read_text(encoding="utf-8")) or {}) if cfg_file.exists() else {}
    posts = load_all(posts_dir, cfg, drafts)
    by_lang = {l: [p for p in posts if p.lang == l] for l in LANGS}

    if out.exists():
        if any(out.iterdir()) and not ((out / "blog.js").exists() and (out / "feed.xml").exists()):
            raise BuildError(f"{out} is not empty and wasn't created by this script")
        shutil.rmtree(out)
    out.mkdir(parents=True)
    shutil.copytree(ROOT / "static", out, dirs_exist_ok=True)
    if (posts_dir / "images").is_dir():
        shutil.copytree(posts_dir / "images", out / "images")

    def write(rel, text):
        f = out / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")

    fallback = ""
    if by_lang["es"]:
        links = " · ".join(f'<a href="{p.url}">{esc(p.title)}</a>' for p in by_lang["es"])
        fallback = f'<noscript><p class="noscript-links" lang="es-AR">En español: {links}</p></noscript>\n'
    write("index.html", page(f"Blog — {AUTHOR}", T["en"]["intro"], bilingual(landing, by_lang, fallback)))
    write("archive/index.html", page(f"Archive — {AUTHOR}", T["en"]["intro"], bilingual(archive, by_lang, fallback), title_es=f"Archivo — {AUTHOR}"))
    for l in LANGS:
        write(T[l]["feed_file"], rss(by_lang[l], l))
        for p in by_lang[l]:
            write(f"{p.slug}/index.html", post_page(p, by_lang[l]))
    return len(posts)


def main():
    ap = argparse.ArgumentParser(description="Build the blog.")
    ap.add_argument("--out", type=Path, default=ROOT.parent / "_site" / "blog")
    ap.add_argument("--posts", type=Path, default=ROOT / "posts")
    ap.add_argument("--drafts", "--include-drafts", action="store_true", help="include drafts (local preview only)")
    args = ap.parse_args()
    try:
        n = build(args.out, args.posts, args.drafts)
    except BuildError as e:
        sys.exit(f"error: {e}")
    print(f"Built {n} posts into {args.out}")


if __name__ == "__main__":
    main()
