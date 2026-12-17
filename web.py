"""Local FastAPI interface for OptiBot. Run with uvicorn web:app."""

from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from google.genai.errors import APIError
from pydantic import BaseModel, ConfigDict, Field

from chat import Reply, ask
from gemini import NETWORK_ERRORS, SetupError, make_client

STATIC = Path(__file__).with_name("static")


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


@app.post("/api/chat")
def chat(payload: ChatRequest, request: Request) -> Reply:
    client = request.app.state.client
    if client is None:
        raise HTTPException(503, "Set API_KEY in .env and restart the app.")
    history = [(turn.question, turn.answer) for turn in payload.history]
    try:
        return ask(client, payload.question, history)
    except SetupError as exc:
        raise HTTPException(503, str(exc)) from exc
    except APIError as exc:
        if exc.code == 429:
            raise HTTPException(
                429, "Gemini is rate limited. Please try again later."
            ) from exc
        raise HTTPException(
            502, "Gemini could not answer. Check the model and API key."
        ) from exc
    except NETWORK_ERRORS as exc:
        raise HTTPException(503, "Could not reach Gemini. Please try again.") from exc
