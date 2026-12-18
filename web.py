"""Local FastAPI interface for OptiBot. Start with uv run web.py."""

import json
from collections.abc import AsyncGenerator
from contextlib import aclosing, asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from google.genai.errors import APIError
from pydantic import BaseModel, ConfigDict, Field

from chat import IncompleteReply, Reply, ask, prepare_stream
from gemini import NETWORK_ERRORS, SetupError, make_client

STATIC = Path(__file__).with_name("static")
SERVICE_ERRORS = (SetupError, APIError, *NETWORK_ERRORS)
STREAM_TYPE = "application/x-ndjson"


@asynccontextmanager
async def lifespan(app: FastAPI):
    load_dotenv()
    try:
        client = make_client()
    except SetupError:
        client = None  # The UI can still explain how to finish setup.
    app.state.client = client
    try:
        yield
    finally:
        if client is not None:
            try:
                await client.aio.aclose()
            finally:
                client.close()


app = FastAPI(title="OptiBot", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


class Turn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    question: str = Field(min_length=1, max_length=2000)
    answer: str = Field(min_length=1, max_length=8000)


class ChatRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    question: str = Field(min_length=1, max_length=2000)
    history: list[Turn] = Field(default_factory=list, max_length=4)


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")


def service_error(exc: Exception) -> HTTPException:
    if isinstance(exc, SetupError):
        return HTTPException(503, str(exc))
    if isinstance(exc, APIError):
        if exc.code == 429:
            return HTTPException(429, "Gemini is rate limited. Please try again later.")
        return HTTPException(
            502, "Gemini could not answer. Check the model and API key."
        )
    if isinstance(exc, NETWORK_ERRORS):
        return HTTPException(503, "Could not reach Gemini. Please try again.")
    return HTTPException(502, "The answer was interrupted. Please try again.")


def start_chat(payload: ChatRequest, request: Request, generate):
    # The synchronous routes run store discovery in FastAPI's thread pool.
    client = request.app.state.client
    if client is None:
        raise HTTPException(503, "Set API_KEY in .env and restart the app.")
    history = [(turn.question, turn.answer) for turn in payload.history]
    try:
        return generate(client, payload.question, history)
    except SERVICE_ERRORS as exc:
        raise service_error(exc) from exc


@app.post("/api/chat")
def chat(payload: ChatRequest, request: Request) -> Reply:
    return start_chat(payload, request, ask)


async def chat_events(
    parts: AsyncGenerator[str | Reply, None],
) -> AsyncGenerator[str, None]:
    try:
        async with aclosing(parts):
            async for part in parts:
                if isinstance(part, Reply):
                    event = {
                        "type": "done",
                        "answer": part.answer,
                        "sources": part.sources,
                    }
                else:
                    event = {"type": "delta", "text": part}
                yield json.dumps(event, ensure_ascii=False) + "\n"
    except (*SERVICE_ERRORS, IncompleteReply, ValueError) as exc:
        # Headers have already been sent. End with a safe, explicit error record.
        yield json.dumps({"type": "error", "detail": service_error(exc).detail}) + "\n"


@app.post(
    "/api/chat/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {STREAM_TYPE: {}}}},
)
def stream_chat(payload: ChatRequest, request: Request) -> StreamingResponse:
    """Stream draft text, then a source-checked answer or an error, one JSON per line."""
    parts = start_chat(payload, request, prepare_stream)
    return StreamingResponse(
        chat_events(parts),
        media_type=STREAM_TYPE,
        headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"},
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
