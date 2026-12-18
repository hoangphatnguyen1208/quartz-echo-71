"""Exercise the web streaming contract without credentials or network calls."""

import json
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from google.genai import types
from google.genai.errors import ClientError

import web
from chat import NO_ANSWER, PROMPT

URL = "https://support.optisigns.com/hc/en-us/articles/12345-setup"
ENDPOINT = "/api/chat/stream"
STOP = types.FinishReason.STOP


def chunk(text="", *, source=None, finish=None):
    metadata = None
    if source:
        metadata = types.GroundingMetadata(
            grounding_chunks=[
                types.GroundingChunk(
                    retrieved_context=types.GroundingChunkRetrievedContext(uri=source)
                )
            ]
        )
    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(parts=[types.Part(text=text)]) if text else None,
                grounding_metadata=metadata,
                finish_reason=finish,
            )
        ]
    )


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(web, "load_dotenv", lambda: None)
    monkeypatch.setenv("STORE_NAME", "test")
    fake = Mock()
    fake.file_search_stores.list.return_value = [
        types.FileSearchStore(display_name="test", name="fileSearchStores/test")
    ]
    fake.aio.aclose = AsyncMock()
    fake.aio.models.generate_content_stream = AsyncMock()
    monkeypatch.setattr(web, "make_client", lambda: fake)
    return fake


def stream(client, *events, history=None):
    async def generate():
        for event in events:
            if isinstance(event, Exception):
                raise event
            yield event

    client.aio.models.generate_content_stream.return_value = generate()
    with TestClient(web.app) as http:
        result = http.post(
            ENDPOINT, json={"question": " How? ", "history": history or []}
        )
    assert result.status_code == 200
    assert result.headers["content-type"].startswith("application/x-ndjson")
    assert "no-store" in result.headers["cache-control"]
    return [json.loads(line) for line in result.text.splitlines()]


def test_grounding_in_final_empty_chunk_and_split_metadata_line(client):
    records = stream(
        client,
        chunk("Café\n- first\n**Arti"),
        chunk("cle URL:** https://evil.test/fake\r"),
        chunk("\n- second\n- third\n- fourth\n- fifth\n-"),
        chunk(" sixth"),
        chunk(source=URL, finish=STOP),
        history=[{"question": "Where?", "answer": "Apps"}],
    )
    answer = "Café\n- first\n- second\n- third\n- fourth\n- fifth"
    assert all(r["type"] == "delta" for r in records[:-1])
    assert "".join(r["text"] for r in records[:-1]).strip() == answer
    assert records[-1] == {"type": "done", "answer": answer, "sources": [URL]}
    request = client.aio.models.generate_content_stream.await_args.kwargs
    assert request["config"].system_instruction == PROMPT
    assert request["config"].tools[0].file_search.file_search_store_names == [
        "fileSearchStores/test"
    ]
    assert [m["parts"][0]["text"] for m in request["contents"]] == [
        "Where?",
        "Apps",
        "How?",
    ]
    client.aio.aclose.assert_awaited_once()
    client.close.assert_called_once()


def test_earlier_metadata_survives_empty_chunks(client):
    records = stream(
        client,
        chunk("Details", source=URL),
        types.GenerateContentResponse(),
        chunk(finish=STOP),
    )
    assert records[-1] == {"type": "done", "answer": "Details", "sources": [URL]}


@pytest.mark.parametrize("source", [None, "https://evil.test/guide"])
def test_unverified_draft_is_replaced(client, source):
    records = stream(client, chunk("Guess"), chunk(source=source, finish=STOP))
    assert records[-1] == {"type": "done", "answer": NO_ANSWER, "sources": []}


@pytest.mark.parametrize(
    "last",
    [
        httpx.ReadError("secret provider detail"),
        ClientError(429, {"message": "secret provider detail"}),
        chunk(finish=types.FinishReason.MAX_TOKENS),
        chunk(),  # EOF without a finish reason
    ],
)
def test_interrupted_answer_is_not_committed(client, last):
    records = stream(client, chunk("partial", source=URL), last)
    assert [r["type"] for r in records] == ["delta", "error"]
    assert (
        records[-1]["detail"] and "secret provider detail" not in records[-1]["detail"]
    )


def test_stream_rejects_invalid_input_and_setup_before_starting(client):
    with TestClient(web.app) as http:
        assert http.post(ENDPOINT, json={"question": " "}).status_code == 422
        client.file_search_stores.list.return_value = []
        assert http.post(ENDPOINT, json={"question": "How?"}).status_code == 503
    client.aio.models.generate_content_stream.assert_not_awaited()


@pytest.mark.anyio
async def test_first_delta_and_cancellation_before_next_chunk(client):
    # TestClient buffers bodies. Read the response iterator to detect buffering
    # in our own code and verify that cancellation closes the provider stream.
    closed = False

    async def generate():
        nonlocal closed
        try:
            yield chunk("First part")
            pytest.fail("Read past the first fragment before sending it")
        finally:
            closed = True

    client.aio.models.generate_content_stream.return_value = generate()
    async with web.app.router.lifespan_context(web.app):
        request = Request({"type": "http", "app": web.app})
        response = web.stream_chat(web.ChatRequest(question="How?"), request)
        body = response.body_iterator
        assert json.loads(await anext(body)) == {"type": "delta", "text": "First part"}
        await body.aclose()
        assert closed
