"""Ask the same grounded assistant from the command line or the web app."""

import argparse
import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import types
from google.genai.errors import APIError

from gemini import NETWORK_ERRORS, SetupError, find_store, make_client

PROMPT = (
    Path(__file__).with_name("system_prompt.txt").read_text(encoding="utf-8").strip()
)
ARTICLE = re.compile(
    r"https://support\.optisigns\.com/hc/en-us/articles/\d+(?:-[^\s<>()[\]]+)?"
)
NO_ANSWER = "I couldn't find an answer in the indexed OptiSigns guides. Try rephrasing your question."


@dataclass
class Reply:
    answer: str
    sources: list[str]


def sources_for(metadata: types.GroundingMetadata | None) -> list[str]:
    """Use retrieved passages, never URLs invented in generated prose."""
    if not metadata:
        return []
    chunks = metadata.grounding_chunks or []
    cited = [
        index
        for support in metadata.grounding_supports or []
        for index in support.grounding_chunk_indices or []
        if 0 <= index < len(chunks)
    ]
    sources = []
    for index in cited or range(len(chunks)):
        context = chunks[index].retrieved_context
        if not context:
            continue
        url = next(
            (
                item.string_value
                for item in context.custom_metadata or []
                if item.key == "url"
            ),
            None,
        )
        if not url:
            match = re.search(r"(?m)^Article URL:\s*(\S+)", context.text or "")
            url = match.group(1) if match else context.uri
        if url and ARTICLE.fullmatch(url) and url not in sources:
            sources.append(url)
        if len(sources) == 3:
            break
    return sources


def parse_reply(response: types.GenerateContentResponse) -> Reply:
    if not response.candidates:
        return Reply(NO_ANSWER, [])
    sources = sources_for(response.candidates[0].grounding_metadata)
    if not sources:
        return Reply(NO_ANSWER, [])

    lines = []
    bullets = 0
    for line in (response.text or "").splitlines():
        if re.match(r"^\s*[-*•#>\s]*Article URL\s*:", line, re.IGNORECASE):
            continue
        if re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", line):
            bullets += 1
            if bullets > 5:
                break
        lines.append(line)
    text = "\n".join(lines).strip()
    return Reply(text, sources) if text else Reply(NO_ANSWER, [])


def ask(
    client: genai.Client, question: str, history: list[tuple[str, str]] | None = None
) -> Reply:
    store = find_store(client)
    messages = []
    for previous, answer in history or []:
        messages.extend(
            [
                {"role": "user", "parts": [{"text": previous}]},
                {"role": "model", "parts": [{"text": answer}]},
            ]
        )
    messages.append({"role": "user", "parts": [{"text": question}]})
    response = client.models.generate_content(
        model=os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite"),
        contents=messages,
        config=types.GenerateContentConfig(
            system_instruction=PROMPT,
            tools=[
                types.Tool(
                    file_search=types.FileSearch(file_search_store_names=[store])
                )
            ],
        ),
    )
    return parse_reply(response)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question", nargs="?", default="How do I add a YouTube video?")
    question = parser.parse_args().question.strip()
    if not 1 <= len(question) <= 2000:
        parser.error("Please ask a question of 1 to 2000 characters.")
    load_dotenv()
    try:
        with make_client() as client:
            reply = ask(client, question)
    except SetupError as exc:
        parser.exit(1, f"{exc}\n")
    except APIError as exc:
        parser.exit(
            1, f"Gemini API error {exc.code}. Check your key, model and quota.\n"
        )
    except NETWORK_ERRORS:
        parser.exit(1, "Could not connect to Gemini. Please try again.\n")
    print(reply.answer)
    for source in reply.sources:
        print(f"Article URL: {source}")


if __name__ == "__main__":
    main()
