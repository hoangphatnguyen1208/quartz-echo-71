"""Exercise the Google SDK's HTTP payloads without network access or a key."""

import json
import logging
from pathlib import Path

import httpx2
from google import genai
from google.genai import types

import gemini
import main
import scraper
import sync
from chat import PROMPT, ask
from scraper import convert_article

STORE = "fileSearchStores/support-123"
DOC = STORE + "/documents/guide"
URL = "https://support.optisigns.com/hc/en-us/articles/123-guide"
QUESTION = "How do I add a YouTube video?"


def test_one_shot_job_and_grounded_chat(monkeypatch, tmp_path, caplog, capsys):
    caplog.set_level(logging.INFO)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STORE_NAME", "support")
    monkeypatch.setattr(sync, "sleep", lambda _: None)
    guide = convert_article(
        {"id": 123, "title": "YouTube", "html_url": URL, "body": "<p>Choose Apps.</p>"}
    )
    monkeypatch.setattr(scraper, "scrape", lambda limit: [guide])
    documents = []

    def handle(request):
        path = request.url.path
        if path.endswith("/fileSearchStores"):
            return httpx2.Response(
                200,
                json={"fileSearchStores": [{"name": STORE, "displayName": "support"}]},
            )
        if path.endswith(STORE + "/documents"):
            return httpx2.Response(200, json={"documents": documents})
        if path.endswith(STORE + ":uploadToFileSearchStore"):
            config = types.UploadToFileSearchStoreConfig.model_validate_json(
                request.content
            )
            assert config.mime_type == "text/markdown"
            assert config.display_name.endswith(".md")
            assert config.chunking_config.white_space_config.max_tokens_per_chunk == 512
            metadata = [
                item.model_dump(by_alias=True) for item in config.custom_metadata
            ]
            documents.append({"name": DOC, "customMetadata": metadata})
            return httpx2.Response(
                200, headers={"x-goog-upload-url": "https://mock.test/content"}, json={}
            )
        if path == "/content":
            assert request.content.decode() == guide.markdown
            return httpx2.Response(
                200,
                headers={"x-goog-upload-status": "final"},
                json={"name": STORE + "/upload/operations/123"},
            )
        if path.endswith("/upload/operations/123"):
            return httpx2.Response(
                200, json={"done": True, "response": {"documentName": DOC}}
            )
        if path.endswith(DOC):
            documents[0]["state"] = "STATE_ACTIVE"
            return httpx2.Response(200, json=documents[0])
        if path.endswith(":generateContent"):
            payload = json.loads(request.content)
            tool = types.Tool.model_validate(payload["tools"][0])
            assert tool.file_search.file_search_store_names == [STORE]
            assert payload["systemInstruction"]["parts"][0]["text"] == PROMPT
            assert payload["contents"][-1]["parts"][0]["text"] == QUESTION
            candidate = {
                "content": {"role": "model", "parts": [{"text": "Choose Apps."}]},
                "groundingMetadata": {
                    "groundingChunks": [
                        {
                            "retrievedContext": {
                                "customMetadata": documents[0]["customMetadata"]
                            }
                        }
                    ]
                },
            }
            return httpx2.Response(200, json={"candidates": [candidate]})
        raise AssertionError(f"Unexpected request to {path}")

    def client():
        assert any(message.startswith("Starting sync") for message in caplog.messages)
        http = httpx2.Client(transport=httpx2.MockTransport(handle))
        return genai.Client(
            api_key="offline-test",
            enterprise=False,
            http_options={"httpx_client": http},
        )

    monkeypatch.setattr(gemini, "make_client", client)
    report = Path("reports/last-run.json")
    assert main.run(1, scrape_only=False) == 0
    first = json.loads(report.read_text())
    assert first["chunks_embedded"] == 1
    assert json.loads(capsys.readouterr().out) == first
    assert (Path("articles") / guide.filename).read_bytes() == guide.markdown.encode()
    assert main.run(1, scrape_only=False) == 0
    assert json.loads(report.read_text())["skipped"] == 1
    assert len(documents) == 1
    with client() as assistant:
        result = ask(assistant, QUESTION)
    assert result.sources == [URL]
    assert result.answer == "Choose Apps."


def test_missing_key_exits_with_failed_report(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("API_KEY", raising=False)
    assert main.run(35, scrape_only=False) == 1
    report = json.loads(Path("reports/last-run.json").read_text())
    assert report["status"] == "failed"
    assert "API_KEY" in report["error"]
