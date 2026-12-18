"""Ask the same grounded assistant from the command line or the web app."""

import argparse
import os
import re
from collections.abc import AsyncGenerator, Iterable
from contextlib import aclosing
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
ARTICLE_LEAD = re.compile(r"^\s*(?:\d+[.)]\s+)?[-*•#>`_\s]*")
ARTICLE_LABEL = "article url"
BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
BULLET_PREFIX = re.compile(r"\s*(?:[-*•]|\d+[.)]?)?")
LINE_ENDS = "\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029"


@dataclass
class Reply:
    answer: str
    sources: list[str]


class IncompleteReply(RuntimeError):
    """Gemini ended generation without a complete answer."""


def sources_for(metadata: types.GroundingMetadata | None) -> list[str]:
    """Use retrieved passages, never URLs invented in generated prose."""
    return _grounded_sources([metadata]) if metadata else []


def _grounded_sources(metadata: Iterable[types.GroundingMetadata]) -> list[str]:
    retrieved = []
    cited = []
    chunks = []
    pending_indices = []
    for item in metadata:
        if item.grounding_chunks:
            chunks = item.grounding_chunks
            retrieved.extend(chunks)
        pending_indices.extend(
            index
            for support in item.grounding_supports or []
            for index in support.grounding_chunk_indices or []
        )
        if chunks:
            cited.extend(
                chunks[index] for index in pending_indices if 0 <= index < len(chunks)
            )
            pending_indices.clear()

    sources = []
    for chunk in cited or retrieved:
        context = chunk.retrieved_context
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


class _AnswerText:
    """Filter a line's prefix before releasing its first characters."""

    def __init__(self) -> None:
        self.pending: str | None = ""
        self.omit_line = False
        self.stopped = False
        self.bullets = 0
        self.after_cr = False

    def feed(self, text: str) -> str:
        if not text or self.stopped:
            return ""
        if self.after_cr:
            text = text.removeprefix("\n")
        self.after_cr = text.endswith("\r")
        output = []
        for piece in text.splitlines(keepends=True):
            ended = piece[-1] in LINE_ENDS
            output.append(
                self._accept(piece.rstrip(LINE_ENDS), "\n" if ended else None)
            )
            if self.stopped:
                break
            if ended:
                self.pending = ""
                self.omit_line = False
        return "".join(output)

    def finish(self) -> str:
        return self._accept("", "") if not self.stopped else ""

    def _accept(self, text: str, ending: str | None) -> str:
        if self.omit_line:
            return ""
        if self.pending is None:
            return text + (ending or "")

        self.pending += text
        label = re.sub(r"\s+", " ", ARTICLE_LEAD.sub("", self.pending)).lower()
        if label.startswith(ARTICLE_LABEL):
            tail = label[len(ARTICLE_LABEL) :].lstrip(" *_`")
            if tail.startswith(":"):
                self.omit_line = True
                return ""
            maybe_article = not tail
        else:
            maybe_article = ARTICLE_LABEL.startswith(label)

        if ending is None and (maybe_article or BULLET_PREFIX.fullmatch(self.pending)):
            return ""
        if ending == "" and label and maybe_article:
            return ""
        if BULLET.match(self.pending):
            self.bullets += 1
            if self.bullets > 5:
                self.stopped = True
                return ""
        output = self.pending + (ending or "")
        self.pending = None
        return output


def _reply(answer: str, sources: list[str]) -> Reply:
    answer = answer.strip()
    return Reply(answer, sources) if answer and sources else Reply(NO_ANSWER, [])


def parse_reply(response: types.GenerateContentResponse) -> Reply:
    if not response.candidates:
        return Reply(NO_ANSWER, [])
    sources = sources_for(response.candidates[0].grounding_metadata)
    answer = _AnswerText()
    return _reply(answer.feed(response.text or "") + answer.finish(), sources)


def _request(
    store: str,
    question: str,
    history: list[tuple[str, str]] | None,
    *,
    streaming: bool = False,
) -> dict:
    messages = []
    for previous, answer in history or []:
        messages.extend(
            [
                {"role": "user", "parts": [{"text": previous}]},
                {"role": "model", "parts": [{"text": answer}]},
            ]
        )
    messages.append({"role": "user", "parts": [{"text": question}]})
    return {
        "model": os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite"),
        "contents": messages,
        "config": types.GenerateContentConfig(
            system_instruction=PROMPT,
            tools=[
                types.Tool(
                    file_search=types.FileSearch(file_search_store_names=[store])
                )
            ],
            automatic_continuation=False if streaming else None,
        ),
    }


def ask(
    client: genai.Client, question: str, history: list[tuple[str, str]] | None = None
) -> Reply:
    response = client.models.generate_content(
        **_request(find_store(client), question, history)
    )
    return parse_reply(response)


def prepare_stream(
    client: genai.Client, question: str, history: list[tuple[str, str]] | None = None
) -> AsyncGenerator[str | Reply, None]:
    request = _request(find_store(client), question, history, streaming=True)

    async def stream() -> AsyncGenerator[str | Reply, None]:
        answer = _AnswerText()
        fragments = []
        metadata = []
        completed = False
        responses = await client.aio.models.generate_content_stream(**request)
        async with aclosing(responses):
            async for response in responses:
                if (
                    response.prompt_feedback
                    and response.prompt_feedback.block_reason
                    not in (None, types.BlockedReason.BLOCKED_REASON_UNSPECIFIED)
                ):
                    raise IncompleteReply("Gemini blocked the question.")
                if not response.candidates:
                    continue
                candidate = response.candidates[0]
                finish = candidate.finish_reason
                if finish not in (None, types.FinishReason.FINISH_REASON_UNSPECIFIED):
                    if finish != types.FinishReason.STOP:
                        raise IncompleteReply(
                            "Gemini stopped before completing the answer."
                        )
                    completed = True
                if candidate.grounding_metadata:
                    metadata.append(candidate.grounding_metadata)
                fragment = answer.feed(response.text or "")
                if fragment:
                    fragments.append(fragment)
                    yield fragment
        if not completed:
            raise IncompleteReply(
                "Gemini ended the stream before completing the answer."
            )
        if fragment := answer.finish():
            fragments.append(fragment)
            yield fragment
        yield _reply("".join(fragments), _grounded_sources(metadata))

    return stream()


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
