from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace

import pytest
from google.genai import types

import sync
from scraper import Article

URL = "https://support.optisigns.com/hc/en-us/articles/42-test"


def article(markdown="# Guide\n\nArticle URL: " + URL + "\n\nSteps here.\n"):
    return Article(42, "Guide", URL, markdown)


def test_split_article_bounds_chunks_and_repeats_source_header():
    source = article("# Guide\n\nArticle URL: " + URL + "\n\n" + "word " * 1200)
    chunks = sync.split_article(source)
    assert len(chunks) > 1
    assert all(len(chunk.split()) <= 450 for chunk in chunks)
    assert all(
        "# Guide" in chunk and "Article URL: " + URL in chunk for chunk in chunks
    )


class FakeDocuments:
    def __init__(self):
        self.items = []

    def list(self, parent):
        assert parent == "stores/test"
        return list(self.items)

    def get(self, name):
        return next(item for item in self.items if item.name == name)

    def delete(self, name, config):
        assert config == {"force": True}
        self.items = [item for item in self.items if item.name != name]


class FakeStore:
    def __init__(self):
        self.documents = FakeDocuments()
        self.uploads = 0
        self.fail_upload = False
        self.fail_on_upload = None

    def upload_to_file_search_store(self, file_search_store_name, file, config):
        assert file_search_store_name == "stores/test"
        assert isinstance(file, BytesIO)
        self.uploads += 1
        if self.fail_upload or self.uploads == self.fail_on_upload:
            return SimpleNamespace(
                done=True, error=RuntimeError("failed"), response=None
            )
        name = f"docs/{self.uploads}"
        metadata = [types.CustomMetadata(**item) for item in config["custom_metadata"]]
        document = types.Document(
            name=name,
            display_name=config["display_name"],
            state=types.DocumentState.STATE_ACTIVE,
            custom_metadata=metadata,
        )
        self.documents.items.append(document)
        return SimpleNamespace(
            done=True, error=None, response=SimpleNamespace(document_name=name)
        )


def fake_client():
    store = FakeStore()
    client = SimpleNamespace(file_search_stores=store, operations=SimpleNamespace())
    return client, store


def test_sync_add_skip_then_update(monkeypatch):
    monkeypatch.setattr(sync, "sleep", lambda _: None)
    client, store = fake_client()
    first = article()
    assert sync.sync_articles(client, "stores/test", [first]) == {
        "added": 1,
        "updated": 0,
        "skipped": 0,
        "files_embedded": 1,
        "chunks_embedded": 1,
    }
    assert sync.sync_articles(client, "stores/test", [first])["skipped"] == 1
    changed = article(first.markdown + "\nUpdated.")
    result = sync.sync_articles(client, "stores/test", [changed])
    assert result["updated"] == 1 and result["chunks_embedded"] == 1
    assert len(store.documents.items) == 1
    metadata = {
        item.key: item.string_value for item in store.documents.items[0].custom_metadata
    }
    assert metadata["sha256"] == sha256(changed.markdown.encode()).hexdigest()


def test_document_scan_progress_precedes_consuming_entire_listing(caplog):
    caplog.set_level("INFO", logger="sync")
    client, _ = fake_client()

    def listing(parent):
        assert "Listing existing Gemini documents" in caplog.messages
        yield types.Document()
        assert "Scanning Gemini document 1" in caplog.messages
        for _ in range(49):
            yield types.Document()
        assert "Scanning Gemini document 50" in caplog.messages
        yield types.Document()

    client.file_search_stores.documents.list = listing
    sync.sync_articles(client, "stores/test", [])
    assert "Gemini scan complete (51 documents, 0 articles)" in caplog.messages


def test_failed_update_keeps_existing_document(monkeypatch):
    monkeypatch.setattr(sync, "sleep", lambda _: None)
    client, store = fake_client()
    original = article()
    sync.sync_articles(client, "stores/test", [original])
    previous = store.documents.items[0]
    store.fail_upload = True
    with pytest.raises(RuntimeError, match="upload failed"):
        sync.sync_articles(
            client, "stores/test", [article(original.markdown + "\nChanged.")]
        )
    assert store.documents.items == [previous]


def test_sync_resumes_partially_uploaded_article(monkeypatch):
    monkeypatch.setattr(sync, "sleep", lambda _: None)
    client, store = fake_client()
    markdown = "# Guide\n\nArticle URL: " + URL + "\n\n" + "word " * 600
    source = article(markdown)
    store.fail_on_upload = 2
    with pytest.raises(RuntimeError, match="upload failed"):
        sync.sync_articles(client, "stores/test", [source])
    assert len(store.documents.items) == 1

    store.fail_on_upload = None
    result = sync.sync_articles(client, "stores/test", [source])
    assert result["added"] == 1
    assert result["chunks_embedded"] == 1
    assert result["files_embedded"] == 1
    assert len(store.documents.items) == 2
