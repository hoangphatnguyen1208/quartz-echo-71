"""Fetch and normalize public English articles from OptiSigns Support."""

import logging
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

import httpx
from bs4 import BeautifulSoup, Tag
from markdownify import MarkdownConverter

logger = logging.getLogger(__name__)
ARTICLE_LOCALE = "en-us"
ARTICLES_URL = (
    f"https://support.optisigns.com/api/v2/help_center/{ARTICLE_LOCALE}/articles"
)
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
CONTACT_FOOTER = re.compile(
    r"Visit the OptiSigns Help Center or contact support@optisigns\.com "
    r"for additional help(?: with [^.!?]+)?\.?",
    re.IGNORECASE,
)
CLOSING_HEADING = re.compile(r"that['’]s all[!.]?(?: congratulations[!.]?)?")
HEADING = re.compile(r"^h[1-6]$")
CALLOUT_LABEL = re.compile(
    r"(?:note|tip|important|warning|caution|reminder|notice)\s*:?", re.IGNORECASE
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


def _is_related_link(item: Tag) -> bool:
    links = item.find_all("a", href=True)
    if len(links) != 1 or item.find(["img", "ul", "ol", "pre", "table"]):
        return False
    link = links[0]
    return item.get_text(strip=True) == link.get_text(strip=True) and (
        "related" in parse_qs(urlsplit(link["href"]).query).get("ref", [])
    )


def _remove_footer_sections(body: BeautifulSoup) -> None:
    for heading in reversed(body.find_all(HEADING)):
        label = " ".join(heading.get_text().split()).casefold()
        block = heading.find_next_sibling()
        if block is None:
            if not CLOSING_HEADING.fullmatch(label) or heading.find("a", href=True):
                continue
        else:
            after = block.find_next_sibling()
            ends_section = (
                after is None or after.name == "hr" or HEADING.fullmatch(after.name)
            )
            if label == "related articles" and block.name in {"ul", "ol"}:
                items = block.find_all("li", recursive=False)
                for item in items:
                    if _is_related_link(item):
                        item.decompose()
                if not items or block.find(True) or block.get_text(strip=True):
                    continue
                block.decompose()
                if not ends_section:
                    continue
            elif (
                label == "contact support"
                and block.name == "p"
                and ends_section
                and CONTACT_FOOTER.fullmatch(" ".join(block.get_text().split()))
            ):
                block.decompose()
            else:
                continue

        divider = heading.find_previous_sibling()
        if divider and divider.name == "p" and not divider.get_text(strip=True):
            children = divider.find_all(True)
            if (
                len(children) == 1
                and children[0].name == "a"
                and children[0].get("name", "").casefold() == label.replace(" ", "")
            ):
                previous = divider.find_previous_sibling()
                divider.decompose()
                divider = previous
        if divider and divider.name == "hr":
            divider.decompose()
        heading.decompose()


def _convert_callout_tables(body: BeautifulSoup) -> None:
    for table in body.find_all("table"):
        if table.find(["caption", "table"]):
            continue
        rows = [
            row.find_all(["th", "td"], recursive=False) for row in table.find_all("tr")
        ]
        if not rows or any(len(row) != 1 for row in rows):
            continue
        cells = [row[0] for row in rows]
        if any(
            cell.get("colspan", "1") != "1" or cell.get("rowspan", "1") != "1"
            for cell in cells
        ):
            continue
        label = cells[0].get_text(" ", strip=True)
        if len(cells) == 1:
            label = next(cells[0].stripped_strings, "").partition(":")[0].strip()
        if not CALLOUT_LABEL.fullmatch(label):
            continue
        quote = body.new_tag("blockquote")
        for cell in cells:
            cell.name = "div"
            quote.append(cell.extract())
        table.replace_with(quote)


def convert_article(raw: dict) -> Article:
    """Convert a Zendesk article body to Markdown with its original URL."""
    article_id = int(raw["id"])
    title = " ".join(raw["title"].split())
    url = raw["html_url"]
    body = BeautifulSoup(raw.get("body") or "", "html.parser")

    for element in body.select(BOILERPLATE):
        element.decompose()
    for paragraph in reversed(body.find_all("p")):
        text = paragraph.get_text()
        if (
            paragraph.find_next_sibling() is None
            and CLOSING_HEADING.fullmatch(" ".join(text.split()).casefold())
            and not paragraph.find(["a", "img"])
        ):
            paragraph.decompose()
            continue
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

    _remove_footer_sections(body)
    headings = body.find_all(HEADING)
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

    _convert_callout_tables(body)

    converter = MarkdownConverter(
        heading_style="atx", bullets="-", code_language_callback=_code_language
    )
    content = converter.convert_soup(body).strip()
    markdown = f"# {title}\n\nArticle URL: {url}\n\n{content}\n"
    return Article(article_id, title, url, markdown)


def scrape(limit: int | None = 35) -> list[Article]:
    """Fetch all public English articles or a limited selection with pinned guides."""
    if limit is not None and limit < 0:
        raise ValueError("Article limit must be non-negative")
    if limit == 0:
        return []

    with httpx.Client(
        timeout=30, follow_redirects=True, transport=httpx.HTTPTransport(retries=2)
    ) as client:
        articles = []
        guide_ids = GUIDE_IDS[:limit] if limit is not None else ()
        for position, article_id in enumerate(guide_ids, start=1):
            logger.info("Fetching pinned Zendesk guide %d/%d", position, len(guide_ids))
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
        visited_pages: set[str] = set()
        params = {
            "page[size]": 100 if limit is None else min(limit, 100),
            "sort_by": "updated_at",
            "sort_order": "desc",
        }

        while next_page and (limit is None or len(articles) < limit):
            if next_page in visited_pages:
                raise RuntimeError("Zendesk repeated an article pagination link")
            visited_pages.add(next_page)
            page_number = len(visited_pages)
            logger.info("Fetching Zendesk page %d", page_number)
            response = client.get(next_page, params=params)
            response.raise_for_status()
            page = response.json()
            for raw in page["articles"]:
                article_id = int(raw["id"])
                if article_id in seen or raw.get("draft") or not raw.get("body"):
                    continue
                if limit is None:
                    locale = raw.get("locale") or ARTICLE_LOCALE
                    if locale.casefold() != ARTICLE_LOCALE:
                        continue
                articles.append(convert_article(raw))
                seen.add(article_id)
                if len(articles) == 1 or len(articles) % 25 == 0:
                    logger.info("Converted to Markdown (%d so far)", len(articles))
                if len(articles) == limit:
                    break
            logger.info(
                "Zendesk page %d complete (%d total)",
                page_number,
                len(articles),
            )
            next_page = (page.get("links") or {}).get("next")
            if limit is None:
                has_more = (page.get("meta") or {}).get("has_more")
                if has_more is False:
                    break
                if has_more and not next_page:
                    raise RuntimeError("Zendesk did not supply the next article page")
            # The next URL already includes the sorting options and cursor.
            params = None

    if limit is None and not articles:
        raise RuntimeError("Zendesk returned no usable English articles")
    if limit is not None and len(articles) < limit:
        raise RuntimeError(
            f"Zendesk returned {len(articles)} usable articles, expected {limit}"
        )
    return articles
