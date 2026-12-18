"""Shared setup for the indexing job and the two chat clients."""

import os

import httpx
import httpx2
from google import genai

# The Gemini SDK can use either HTTP transport. Zendesk uses httpx.
NETWORK_ERRORS = (httpx.RequestError, httpx2.RequestError)


class SetupError(RuntimeError):
    """An operator action is required before this command can run."""


def make_client() -> genai.Client:
    key = os.getenv("API_KEY", "").strip()
    if not key:
        raise SetupError("Set API_KEY in .env and restart the app.")
    return genai.Client(api_key=key, enterprise=False, http_options={"timeout": 60_000})


def find_store(client: genai.Client, *, create: bool = False) -> str:
    """Resolve the same store on a fresh runner without a local state file."""
    label = os.getenv("STORE_NAME", "quartz-echo-71").strip()
    if not label:
        raise SetupError("STORE_NAME cannot be empty.")
    stores = client.file_search_stores
    matches = [s for s in stores.list() if s.display_name == label]
    if len(matches) > 1:
        raise SetupError(
            "Multiple stores have the same STORE_NAME. Choose a unique name."
        )
    if matches:
        return matches[0].name
    if not create:
        raise SetupError(
            "No knowledge base found. Create it with 'uv run main.py --all'."
        )
    return stores.create(
        config={"display_name": label, "embedding_model": "models/gemini-embedding-2"}
    ).name
