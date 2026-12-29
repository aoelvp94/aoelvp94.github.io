# Writing for the blog

Each post is one Markdown file in `blog/posts/`. When you push to `main`, GitHub Actions builds the post pages, the front page, the archive, series navigation, translation links and the RSS feeds.

## Publish a post

1. Copy `posts/_template.md` to a new file in `posts/`. The file name becomes the URL: `posts/my-new-post.md` is published at `/blog/my-new-post/`.
2. Fill in the frontmatter and write the post below it.
3. Set `draft: false`.
4. Push or merge to `main`.

```yaml
---
title: "My new post"
date: 2027-01-15
lang: en                      # en or es
tags: [Airflow, Postgres]
series: ingestion-pods        # optional
series_order: 4               # optional, otherwise ordered by date
translation: my-new-post      # optional, same key on the ES and EN versions
excerpt: "One or two sentences for the card."   # optional
draft: false
---
```

Only `title`, `date` and `lang` are required. Put quotes around a title that contains a colon. A date prefix in the file name (`2027-01-15-my-new-post.md`) is left out of the URL.

## Drafts

`draft: true` keeps a post off the site and out of the feeds. This repository is public, so anyone can still read the file on GitHub. Keep anything private outside the repo.

## Translations

Give both versions the same `translation` key and different `lang` values. They link to each other automatically. A post without a translation appears only in its own language.

## Series

Posts with the same `series` value are grouped on the front page and get previous/next links. Any name works. To give a series a title and description in each language, add it to `series.yml`.

## Extras

- **Link to another post:** `[see this](other-post.md)`
- **Images:** put them in `posts/images/` and write `![Alt text](images/photo.jpg)`.
- **Bar chart:**

````markdown
```chart
title: Time to recover
bars:
  - label: Before · 20 min
    value: 20
  - label: After · 6 min
    value: 6
    color: green    # blue, gray or green
note: Optional footnote
```
````

## Preview locally

```sh
pip install -r blog/requirements.txt
python3 blog/gen.py --drafts   # or --include-drafts          # drop --drafts to see only published posts
ln -sfn "$PWD/i18n" _site/i18n
python3 -m http.server 8000 -d _site  # open http://localhost:8000/blog/
```

Feeds live at `/blog/feed.xml` (English) and `/blog/feed-es.xml` (Spanish). Styles are in `static/blog.css`.
