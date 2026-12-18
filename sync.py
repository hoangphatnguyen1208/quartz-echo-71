"""Synchronize OptiSigns article chunks with a Gemini File Search store."""

import logging
import re
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from time import sleep

from google import genai
from google.genai import errors, types

from scraper import Article

logger = logging.getLogger(__name__)
MAX_CHUNK_WORDS = 450
POLL_ATTEMPTS = 90
POLL_INTERVAL = 2
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


class SyncError(RuntimeError):
    """An indexing failure that can safely appear in the run report."""


def _closes_fence(line: str, fence: str) -> bool:
    stripped = line.lstrip(" ")
    return (
        len(line) - len(stripped) <= 3
        and stripped.startswith(fence)
        and not stripped.rstrip().strip(fence[0])
    )


def _markdown_blocks(body: str) -> Iterator[str]:
    lines: list[str] = []
    fence = None
    for line in body.splitlines():
        if fence:
            lines.append(line)
            if _closes_fence(line, fence):
                yield "\n".join(lines)
                lines = []
                fence = None
            continue

        opening = FENCE.match(line)
        blank = not line.strip()
        if (opening or blank) and lines:
            yield "\n".join(lines)
            lines = []
        if opening:
            fence = opening[1]
        if not blank:
            lines.append(line)

    if lines:
        yield "\n".join(lines)


def _split_block(block: str, budget: int) -> Iterator[str]:
    if len(block.split()) <= budget:
        yield block
        return

    opening, _, body = block.partition("\n")
    fenced = FENCE.match(opening)
    closing = ""
    if fenced:
        closing = fenced[1]
        preceding, _, last_line = body.rpartition("\n")
        if _closes_fence(last_line, closing):
            body = preceding
        budget -= len(opening.split()) + 1
    else:
        body = block
    if budget < 1:
        raise ValueError("Markdown fence leaves no room for its contents")

    words = list(re.finditer(r"\S+", body))
    start = 0
    for index in range(0, len(words), budget):
        end = words[min(index + budget, len(words)) - 1].end()
        piece = body[start:end].lstrip("\n")
        yield f"{opening}\n{piece}\n{closing}" if fenced else piece
        start = end


def split_article(article: Article) -> list[str]:
    """Split Markdown into bounded chunks with a title and source URL in each."""
    header = f"# {article.title}\n\nArticle URL: {article.url}\n\n"
    body = article.markdown.removeprefix(header)
    budget = MAX_CHUNK_WORDS - len(header.split())
    if budget < 0 or (budget == 0 and body.strip()):
        raise ValueError(f"Article {article.id} has a title or URL too long to chunk")

    chunks: list[str] = []
    blocks: list[str] = []
    words = 0
    for block in _markdown_blocks(body):
        for piece in _split_block(block, budget):
            size = len(piece.split())
            if words + size > budget:
                chunks.append(header + "\n\n".join(blocks) + "\n")
                blocks = []
                words = 0
            blocks.append(piece)
            words += size
    if blocks or not chunks:
        chunks.append((header + "\n\n".join(blocks)).rstrip() + "\n")
    return chunks


@dataclass(frozen=True)
class _IndexedPart:
    name: str
    state: types.DocumentState | None
    digest: str
    part: int
    parts: int
    url: str

    def matches(self, digest: str, parts: int, url: str) -> bool:
        return (self.digest, self.parts, self.url) == (digest, parts, url)


def _list_parts(client: genai.Client, store_name: str) -> dict[str, list[_IndexedPart]]:
    index: dict[str, list[_IndexedPart]] = defaultdict(list)
    logger.info("Listing existing Gemini documents")
    documents = client.file_search_stores.documents.list(parent=store_name)
    count = 0
    for count, doc in enumerate(documents, start=1):
        if count == 1 or count % 50 == 0:
            logger.info("Scanning Gemini document %d", count)
        metadata = {item.key: item.string_value for item in doc.custom_metadata or []}
        article_id = metadata.get("article_id")
        digest = metadata.get("sha256")
        url = metadata.get("url")
        if not (doc.name and article_id and digest and url):
            continue
        try:
            part = int(metadata.get("part") or "")
            parts = int(metadata.get("parts") or "")
        except ValueError:
            continue
        if 1 <= part <= parts:
            index[article_id].append(
                _IndexedPart(doc.name, doc.state, digest, part, parts, url)
            )
    logger.info("Gemini scan complete (%d documents, %d articles)", count, len(index))
    return index


def _wait_for_document(client: genai.Client, name: str) -> bool:
    for attempt in range(POLL_ATTEMPTS):
        if attempt == 1:
            logger.info("Waiting for Gemini document indexing")
        if attempt:
            sleep(POLL_INTERVAL)
        try:
            document = client.file_search_stores.documents.get(name=name)
        except errors.APIError as error:
            if error.code == 404:
                continue  # A completed upload can take a moment to appear.
            raise
        if document.state == types.DocumentState.STATE_ACTIVE:
            return True
        if document.state == types.DocumentState.STATE_FAILED:
            return False
    raise SyncError("Gemini File Search document did not become active in time.")


def _upload_part(
    client: genai.Client,
    store_name: str,
    article: Article,
    markdown: str,
    metadata: dict[str, str],
) -> str:
    stem = article.filename.removesuffix(".md")
    part = metadata["part"]
    with BytesIO(markdown.encode("utf-8")) as source:
        operation = client.file_search_stores.upload_to_file_search_store(
            file_search_store_name=store_name,
            file=source,
            config={
                "display_name": f"{stem}-part-{part}.md",
                "mime_type": "text/markdown",
                "chunking_config": {
                    "white_space_config": {
                        "max_tokens_per_chunk": 512,
                        "max_overlap_tokens": 0,
                    }
                },
                "custom_metadata": [
                    {"key": key, "string_value": value}
                    for key, value in metadata.items()
                ],
            },
        )
    if not operation.done:
        logger.info("Waiting for Gemini upload (article %d, part %s)", article.id, part)
    for _ in range(POLL_ATTEMPTS):
        if operation.done:
            break
        sleep(POLL_INTERVAL)
        operation = client.operations.get(operation)

    label = f"article {article.id}, part {part}"
    if not operation.done:
        raise SyncError(f"Gemini File Search upload timed out for {label}")
    if operation.error:
        raise SyncError(f"Gemini File Search upload failed for {label}")
    name = operation.response.document_name if operation.response else None
    if not name:
        raise SyncError(f"Gemini File Search returned no document for {label}")
    if not _wait_for_document(client, name):
        raise SyncError(f"Gemini File Search indexing failed for {label}")
    return name


def sync_articles(
    client: genai.Client, store_name: str, articles: list[Article]
) -> dict[str, int]:
    """Upload changes, confirm every replacement part, and then remove old parts."""
    index = _list_parts(client, store_name)
    stats = {
        "added": 0,
        "updated": 0,
        "skipped": 0,
        "files_embedded": 0,
        "chunks_embedded": 0,
    }
    unique_articles = {article.id: article for article in articles}
    total = len(unique_articles)
    for position, article in enumerate(unique_articles.values(), start=1):
        article_id = str(article.id)
        digest = sha256(article.markdown.encode("utf-8")).hexdigest()
        chunks = split_article(article)
        previous = index.get(article_id, [])
        matching: dict[int, list[_IndexedPart]] = defaultdict(list)
        for entry in previous:
            if entry.matches(digest, len(chunks), article.url):
                matching[entry.part].append(entry)

        keep = set()
        uploads = 0
        for part, markdown in enumerate(chunks, start=1):
            candidates = matching[part]
            name = next(
                (
                    entry.name
                    for entry in candidates
                    if entry.state == types.DocumentState.STATE_ACTIVE
                ),
                None,
            )
            if name is None:
                name = next(
                    (
                        entry.name
                        for entry in candidates
                        if entry.state != types.DocumentState.STATE_FAILED
                        and _wait_for_document(client, entry.name)
                    ),
                    None,
                )
            if name is None:
                logger.info(
                    "[%d/%d] Uploading %s (part %d/%d)",
                    position,
                    total,
                    article.filename,
                    part,
                    len(chunks),
                )
                name = _upload_part(
                    client,
                    store_name,
                    article,
                    markdown,
                    {
                        "article_id": article_id,
                        "sha256": digest,
                        "part": str(part),
                        "parts": str(len(chunks)),
                        "url": article.url,
                    },
                )
                uploads += 1
            keep.add(name)

        for entry in previous:
            if entry.name in keep:
                continue
            try:
                client.file_search_stores.documents.delete(
                    name=entry.name, config={"force": True}
                )
            except errors.APIError as error:
                if error.code != 404:
                    raise

        if uploads:
            changed = any(
                not entry.matches(digest, len(chunks), article.url)
                for entry in previous
            )
            action = "updated" if changed else "added"
            stats["files_embedded"] += 1
            stats["chunks_embedded"] += uploads
        else:
            action = "skipped"
        stats[action] += 1
        logger.info(
            "[%d/%d] %s %s (%d new %s)",
            position,
            total,
            action,
            article.filename,
            uploads,
            "chunk" if uploads == 1 else "chunks",
        )
    return stats
