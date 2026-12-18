import json
import runpy
import sys

import httpx
import pytest

import scraper
from scraper import Article, convert_article


def test_convert_article_preserves_structure_and_relative_links():
    article = convert_article(
        {
            "id": "42",
            "title": "  Set   up a display ",
            "html_url": "https://support.optisigns.com/hc/en-us/articles/42-setup",
            "body": """<nav>Navigation noise</nav><h2>First steps</h2>
        <p>Visit <a href="/hc/en-us/articles/99">the guide</a>.</p>
        <pre><code class="language-python">print("hello")</code></pre>
        <div class="advertisement">Buy now</div>""",
        }
    )
    assert article == Article(
        42,
        "Set up a display",
        "https://support.optisigns.com/hc/en-us/articles/42-setup",
        article.markdown,
    )
    assert "## First steps" in article.markdown
    assert "[the guide](/hc/en-us/articles/99)" in article.markdown
    assert "```python" in article.markdown and 'print("hello")' in article.markdown
    assert (
        "Navigation noise" not in article.markdown and "Buy now" not in article.markdown
    )
    assert "Article URL: " + article.url in article.markdown


def test_filename_is_stable_ascii_slug_with_id_and_fallback():
    assert (
        Article(7, "Crème & Display Setup!", "https://example.test", "").filename
        == "creme-display-setup-7.md"
    )
    assert Article(8, "你好", "https://example.test", "").filename == "article-8.md"


def test_convert_article_cleans_note_table_and_related_footer():
    article = convert_article(
        {
            "id": "9",
            "title": "Guide",
            "html_url": "https://support.optisigns.com/hc/en-us/articles/9",
            "body": """<table><tr><td><strong>NOTE:</strong> Keep <a href="/guide">this link</a>.</td></tr></table>
        <table><tr><th>Plan</th><th>Feature</th></tr><tr><td>Basic</td><td>Signs</td></tr></table>
        <p>Main content stays.</p><h2>Related Articles</h2>
        <ul><li><a href="/articles/10?ref=related">More</a></li></ul>
        <h3>Next step</h3><p>Click Save.</p><p>That’s all!</p>""",
        }
    )
    assert "> **NOTE:** Keep [this link](/guide)." in article.markdown
    assert "| Plan | Feature |" in article.markdown
    assert "Main content stays." in article.markdown
    assert "### Next step" in article.markdown
    assert "Related Articles" not in article.markdown
    assert "That’s all!" not in article.markdown


def _raw(article_id, locale="en-us", body="<p>Content</p>", draft=False):
    return {
        "id": article_id,
        "title": f"Guide {article_id}",
        "html_url": f"https://support.optisigns.com/hc/{locale}/articles/{article_id}",
        "body": body,
        "draft": draft,
        "locale": locale,
    }


def _serve_pages(monkeypatch, pages):
    calls = []

    def handle(request):
        assert request.url.path.endswith("/help_center/en-us/articles.json")
        assert len(calls) < len(pages), "Unexpected additional page"
        calls.append(request.url)
        return httpx.Response(200, json=pages[len(calls) - 1])

    monkeypatch.setattr(
        httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(handle)
    )
    return calls


def test_unlimited_scan_follows_cursor_and_filters_catalog(monkeypatch):
    # Cursor pages may contain no new usable articles before the last page.
    batches = [[_raw(i) for i in range(n, n + 100)] for n in (1, 101, 201, 301)]
    batches.append(
        [_raw(400), _raw(501, "fr"), _raw(502, body=""), _raw(503, draft=True)]
    )
    batches.append([_raw(401)])
    pages = [
        {
            "articles": batch,
            "meta": {"has_more": i + 1 < len(batches)},
            "links": {"next": f"{scraper.ARTICLES_URL}.json?page%5Bafter%5D={i + 1}"},
        }
        for i, batch in enumerate(batches)
    ]
    calls = _serve_pages(monkeypatch, pages)
    articles = scraper.scrape(limit=None)
    assert [a.id for a in articles] == list(range(1, 402))
    assert calls[0].params["page[size]"] == "100"
    assert [str(url) for url in calls[1:]] == [p["links"]["next"] for p in pages[:-1]]


def test_page_progress_is_logged_before_following_request(monkeypatch, caplog):
    caplog.set_level("INFO", logger="scraper")
    pages = [
        {
            "articles": [_raw(1)],
            "meta": {"has_more": True},
            "links": {"next": scraper.ARTICLES_URL + ".json?page=2"},
        },
        {"articles": [_raw(2)], "meta": {"has_more": False}},
    ]
    calls = []

    def handle(request):
        assert f"Fetching Zendesk page {len(calls) + 1}" in caplog.messages
        if len(calls) == 1:
            assert any("Zendesk page 1 complete" in line for line in caplog.messages)
        calls.append(request.url)
        return httpx.Response(200, json=pages[len(calls) - 1])

    monkeypatch.setattr(
        httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(handle)
    )
    articles = scraper.scrape(limit=None)
    assert [item.id for item in articles] == [1, 2]


@pytest.mark.parametrize(
    "pages",
    [
        [{"articles": [_raw(1)], "links": {"next": scraper.ARTICLES_URL + ".json"}}],
        [{"articles": [_raw(1)], "meta": {"has_more": True}, "links": {}}],
        [{"articles": [], "meta": {"has_more": False}}],
    ],
    ids=["repeated-cursor", "missing-next-link", "empty-catalog"],
)
def test_unlimited_scan_rejects_invalid_or_empty_catalog(monkeypatch, pages):
    _serve_pages(monkeypatch, pages)
    with pytest.raises(RuntimeError):
        scraper.scrape(limit=None)


def test_full_scrape_cli_saves_english_catalog_without_key(monkeypatch, tmp_path):
    _serve_pages(monkeypatch, [{"articles": [_raw(1)], "meta": {"has_more": False}}])
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("API_KEY", raising=False)
    monkeypatch.setattr(sys, "argv", ["main.py", "--all", "--scrape-only"])

    with pytest.raises(SystemExit) as result:
        runpy.run_module("main", run_name="__main__")
    assert result.value.code == 0
    report = json.loads((tmp_path / "reports/last-run.json").read_text())
    assert report["status"] == "ok"
    assert report["scope"] == "all" and report["locale"] == "en-us"
    assert report["mode"] == "scrape-only" and report["scraped"] == 1
    assert (tmp_path / "articles/guide-1-1.md").is_file()
