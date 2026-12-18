# Quartz Echo · OptiBot

OptiBot answers OptiSigns questions with [Gemini File Search](https://ai.google.dev/gemini-api/docs/file-search). The web app and CLI share a [prompt](system_prompt.txt) and cite up to three articles. Without a verified source, OptiBot says it couldn't find an answer.

[Daily job logs](https://github.com/hoangphatnguyen1208/quartz-echo-71/actions/workflows/daily.yml) · [Full cloud sync](https://github.com/hoangphatnguyen1208/quartz-echo-71/actions/runs/50112996799) · [Chat screenshot](docs/youtube-answer.png)

## Verified results

The 17 December 2026 [English import](docs/english-full-sync.json) covered **399 articles**. The [audit](docs/english-full-audit.json) found **969 active chunks** with no gaps or duplicates.

| Run | Articles checked | Added | Updated | Skipped | New chunks |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Initial import](docs/first-sync.json) | 35 | 35 | 0 | 0 | 100 |
| [Second local sync](docs/second-sync.json) | 35 | 11 | 0 | 24 | 13 |
| [GitHub Actions, all English articles](docs/hosted-sync.json) | 399 | 0 | 0 | 399 | 0 |

## Run locally

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and copy [.env.sample](.env.sample) to `.env` if needed. Set `API_KEY` to a [Google AI Studio key](https://aistudio.google.com/api-keys). Use the same Google project and `STORE_NAME` for indexing and chat.

With an indexed store, start the web app with **`uv run web.py`** and open [localhost:8000](http://127.0.0.1:8000). uv prepares Python 3.12 and the dependencies in [uv.lock](uv.lock) automatically.

```sh
uv run pytest -q                    # Offline tests
uv run main.py --all --scrape-only  # Preview all English articles without a key
uv run main.py --all                # Create or update the full English index
uv run chat.py "How do I add a YouTube video?"
```

The web app streams a draft from `POST /api/chat/stream` (NDJSON). **Stop** discards the draft. Only the final response includes source links and enters chat history. `POST /api/chat` still returns a single JSON response.

For a smaller local run, omit `--all` (35 articles) or pass `--limit N`. The job logs progress to stderr as it runs and writes the final JSON report to stdout and `reports/last-run.json`.

To reproduce the daily sync in Docker, use the same `.env` file.

```sh
docker build -t main.py .
docker run --rm --env-file .env main.py python main.py --all
```

## Daily updates

The [workflow](.github/workflows/daily.yml) is scheduled for **07:00 Vietnam time (00:00 UTC)**. Set the Actions secret `API_KEY`. The `STORE_NAME` variable defaults to `quartz-echo-71`. GitHub retains each `last-run` JSON artifact for 30 days. Manual runs can skip Gemini.

1. Each run checks **all public English articles** (`en-us`) by following Zendesk's pagination links to the last page. The scraper skips drafts, empty bodies and duplicate IDs, then saves Markdown in `articles/`.
2. Chunks include the title and URL within 450 words. Splits favor paragraph boundaries and preserve code fences. File Search uses a 512-token whitespace limit with zero overlap.
3. The job compares IDs, SHA-256 hashes, URLs and part numbers. It only uploads missing or changed chunks, then removes old versions once replacements are active. Articles removed from Zendesk stay indexed. New stores use `gemini-embedding-2`.

<details>
<summary>Local web chat · How do I add a YouTube video?</summary>

The answer cites the [OptiSigns YouTube guide](https://support.optisigns.com/hc/en-us/articles/360051014713-How-to-Use-YouTube-with-OptiSigns).

![Gemini explains how to create and deploy a YouTube asset and links to the original support article](docs/youtube-answer.png)

</details>
