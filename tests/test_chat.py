from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient
from google.genai import types

import web
from chat import NO_ANSWER, parse_reply
from gemini import SetupError, make_client

URL = "https://support.optisigns.com/hc/en-us/articles/12345-setup"


def response(text="A useful answer.", metadata=None):
    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(parts=[types.Part(text=text)]),
                grounding_metadata=metadata,
            )
        ]
    )


def grounding(url=URL, indices=None):
    return types.GroundingMetadata(
        grounding_chunks=[
            types.GroundingChunk(
                retrieved_context=types.GroundingChunkRetrievedContext(uri=url)
            )
        ],
        grounding_supports=[
            types.GroundingSupport(grounding_chunk_indices=indices or [0])
        ],
    )


def test_parse_reply_uses_grounding_sources_only_and_limits_bullets():
    text = "Answer\nArticle URL: https://evil.test/fake\n" + "\n".join(
        f"- point {i}" for i in range(7)
    )
    result = parse_reply(response(text, grounding()))
    assert URL in result.sources
    assert "evil.test" not in result.answer
    assert "point 4" in result.answer and "point 5" not in result.answer


def test_parse_reply_rejects_missing_or_out_of_domain_grounding():
    assert parse_reply(response("Guess", None)).answer == NO_ANSWER
    assert (
        parse_reply(response("Guess", grounding("https://evil.test/article"))).sources
        == []
    )


def test_parse_reply_returns_three_grounded_sources_in_citation_order():
    urls = [
        f"https://support.optisigns.com/hc/en-us/articles/{i}" for i in (3, 1, 2, 4)
    ]
    metadata = types.GroundingMetadata(
        grounding_chunks=[
            types.GroundingChunk(
                retrieved_context=types.GroundingChunkRetrievedContext(uri=url)
            )
            for url in urls
        ],
        grounding_supports=[
            types.GroundingSupport(grounding_chunk_indices=[2, 0, 2, 1, 3])
        ],
    )
    assert parse_reply(response("Answer", metadata)).sources == [
        urls[2],
        urls[0],
        urls[1],
    ]


def test_grounded_sources_use_custom_url_then_article_url_fallback():
    fallback = URL.replace("12345", "56789")
    contexts = [
        types.GroundingChunkRetrievedContext(
            uri="files/opaque",
            custom_metadata=[types.CustomMetadata(key="url", string_value=URL)],
        ),
        types.GroundingChunkRetrievedContext(
            uri="files/opaque2", text=f"Article URL: {fallback}"
        ),
    ]
    metadata = types.GroundingMetadata(
        grounding_chunks=[types.GroundingChunk(retrieved_context=c) for c in contexts]
    )
    assert parse_reply(response("Answer", metadata)).sources == [URL, fallback]


def test_make_client_requires_key_and_uses_fake_client(monkeypatch):
    monkeypatch.delenv("API_KEY", raising=False)
    monkeypatch.setattr(web, "load_dotenv", lambda: None)
    with pytest.raises(SetupError):
        make_client()
    fake = Mock()
    monkeypatch.setattr("gemini.genai.Client", lambda **kwargs: fake)
    monkeypatch.setenv("API_KEY", "test-key")
    assert make_client() is fake


def test_chat_validation_and_success(monkeypatch):
    monkeypatch.setattr(web, "load_dotenv", lambda: None)
    fake_client = Mock()
    fake_client.aio.aclose = AsyncMock()
    monkeypatch.setattr(web, "make_client", lambda: fake_client)
    ask = Mock(return_value={"answer": "OK", "sources": [URL]})
    monkeypatch.setattr(web, "ask", ask)
    with TestClient(web.app) as test_client:
        assert test_client.post("/api/chat", json={"question": "  "}).status_code == 422
        assert (
            test_client.post("/api/chat", json={"question": "x" * 2001}).status_code
            == 422
        )
        result = test_client.post("/api/chat", json={"question": " How? "})
        assert result.status_code == 200
        assert result.json() == {"answer": "OK", "sources": [URL]}
        ask.assert_called_once_with(fake_client, "How?", [])
    fake_client.aio.aclose.assert_awaited_once()
    fake_client.close.assert_called_once()


def test_chat_without_key_keeps_ui_available(monkeypatch):
    monkeypatch.setattr(web, "load_dotenv", lambda: None)
    monkeypatch.delenv("API_KEY", raising=False)
    with TestClient(web.app) as unavailable:
        assert unavailable.get("/").status_code == 200
        assert unavailable.get("/.env").status_code == 404
        for path in ("/api/chat", "/api/chat/stream"):
            assert unavailable.post(path, json={"question": "How?"}).status_code == 503
