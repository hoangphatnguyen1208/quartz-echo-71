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
