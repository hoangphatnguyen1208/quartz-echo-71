"""Fetch and normalize public English articles from OptiSigns Support."""

import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx
from bs4 import BeautifulSoup, Tag
from markdownify import MarkdownConverter

ARTICLES_URL = "https://support.optisigns.com/api/v2/help_center/en-us/articles"
YOUTUBE_ARTICLE_ID = 360051014713
GUIDE_IDS = (YOUTUBE_ARTICLE_ID, 360016374813, 28295104605843)
BOILERPLATE = (
    "script, style, noscript, template, nav, header, footer, "
    "[role=navigation], [hidden], .ad, .ads, .advertisement, .promo-banner, "
    ".breadcrumbs, .related-articles, .article-votes"
)
SUPPORT_FOOTER = re.compile(
    r"(?:OptiSigns is the leader in digital signage software\.\s*)?"
    r"If you have any additional questions, concerns,? or any feedback about OptiSigns, "
    r"feel free to reach out to our support team at\s*support@optisigns\.com\.?\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Article:
    id: int
    title: str
    url: str
    markdown: str

    @property
    def filename(self) -> str:
        normalized = unicodedata.normalize("NFKD", self.title).casefold()
        ascii_title = normalized.encode("ascii", "ignore").decode("ascii")
        slug = re.sub(r"[^a-z0-9]+", "-", ascii_title).strip("-")[:80].rstrip("-")
        return f"{slug or 'article'}-{self.id}.md"


def _code_language(pre: Tag) -> str:
    code = pre.find("code")
    classes = pre.get("class", []) + (code.get("class", []) if code else [])
    for name in classes:
        if re.fullmatch(r"language-[\w+-]+", name) and name != "language-auto":
            return name.removeprefix("language-")
    return ""


def convert_article(raw: dict) -> Article:
    """Convert a Zendesk article body to Markdown with its original URL."""
    article_id = int(raw["id"])
    title = " ".join(raw["title"].split())
    url = raw["html_url"]
    body = BeautifulSoup(raw.get("body") or "", "html.parser")

    for element in body.select(BOILERPLATE):
        element.decompose()
    for paragraph in body.find_all("p"):
        text = paragraph.get_text()
        match = SUPPORT_FOOTER.search(text)
        if not match:
            continue
        remaining = match.start()
        if not text[:remaining].strip():
            paragraph.decompose()
            continue
        for chunk in list(paragraph.strings):
            if remaining == 0:
                chunk.extract()
            elif len(chunk) > remaining:
                chunk.replace_with(chunk[:remaining])
                remaining = 0
            else:
                remaining -= len(chunk)

    headings = body.find_all(re.compile(r"^h[1-6]$"))
    if headings and " ".join(headings[0].get_text().split()) == title:
        headings.pop(0).decompose()
    for heading in headings:
        if heading.name == "h1":
            heading.name = "h2"

    for frame in body.find_all("iframe"):
        source = frame.get("src")
        if source:
            link = body.new_tag("a", href=source)
            link.string = frame.get("title") or "Watch the embedded video"
            frame.replace_with(link)
        else:
            frame.decompose()

    for element in body.select("a[href], img[src]"):
        attr = "href" if element.name == "a" else "src"
        target = element[attr].strip()
        if target and urlsplit(target).scheme in {"", "http", "https", "mailto", "tel"}:
            element[attr] = target
        elif element.name == "a":
            del element[attr]
        else:
            element.unwrap()

    for table in body.find_all("table"):
        cells = table.find_all(["th", "td"])
        if len(cells) == 1 and not table.find("caption"):
            # Zendesk uses single-cell tables to lay out notes and tips.
            table.replace_with(*list(cells[0].children))

    converter = MarkdownConverter(
        heading_style="atx", bullets="-", code_language_callback=_code_language
    )
    content = converter.convert_soup(body).strip()
    markdown = f"# {title}\n\nArticle URL: {url}\n\n{content}\n"
    return Article(article_id, title, url, markdown)


def scrape(limit: int = 35) -> list[Article]:
    """Fetch the suggested-question guides and the latest updated articles."""
    if limit < 0:
        raise ValueError("Article limit must be non-negative")
    if limit == 0:
        return []

    with httpx.Client(
        timeout=30, follow_redirects=True, transport=httpx.HTTPTransport(retries=2)
    ) as client:
        articles = []
        for article_id in GUIDE_IDS[:limit]:
            response = client.get(f"{ARTICLES_URL}/{article_id}.json")
            response.raise_for_status()
            guide = response.json()["article"]
            if not guide.get("body"):
                raise RuntimeError(
                    f"The OptiSigns guide {article_id} has no article body"
                )
            articles.append(convert_article(guide))

        seen = {article.id for article in articles}
        next_page = ARTICLES_URL + ".json"
        params = {
            "page[size]": min(limit, 100),
            "sort_by": "updated_at",
            "sort_order": "desc",
        }

        while len(articles) < limit and next_page:
            response = client.get(next_page, params=params)
            response.raise_for_status()
            page = response.json()
            for raw in page["articles"]:
                article_id = int(raw["id"])
                if article_id in seen or raw.get("draft") or not raw.get("body"):
                    continue
                articles.append(convert_article(raw))
                seen.add(article_id)
                if len(articles) == limit:
                    break
            next_page = page.get("links", {}).get("next")
            # The next URL already includes the sorting options and cursor.
            params = None

    if len(articles) < limit:
        raise RuntimeError(
            f"Zendesk returned {len(articles)} usable articles, expected {limit}"
        )
    return articles
