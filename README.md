# Quartz Echo · OptiBot

OptiBot answers OptiSigns support questions with [Gemini File Search](https://ai.google.dev/gemini-api/docs/file-search). The web app and CLI share the [system prompt](system_prompt.txt) and cite up to three retrieved articles. Without a verified source, the bot says it could not find an answer.

## Run locally

Activate a Python 3.12 virtual environment. If `.env` is missing, copy [.env.sample](.env.sample) to `.env`. Set `API_KEY` to a [Google AI Studio key](https://aistudio.google.com/api-keys). Keep the same dedicated `STORE_NAME` across runs.

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q               # Offline tests, including Google SDK requests
python main.py --scrape-only      # Save Markdown without a Gemini key
python main.py                    # Scrape and index once
python chat.py "How do I add a YouTube video?"
python -m uvicorn web:app         # http://127.0.0.1:8000
```

The web app stores up to 20 chats in the browser and sends the last four exchanges for follow-ups. The key stays on the server.

## Indexing and daily runs

Each run saves 35 English articles under `articles/` by default. Three guides cover YouTube, screen pairing and playlists. The rest come from Zendesk in descending update order. Use `--limit 100` to widen the window. Older articles stay indexed.

The splitter prefers paragraph boundaries and preserves fenced code. Each part repeats the title and URL within a 450-word budget. File Search receives one Markdown file per part with a 512-word limit and zero overlap. The report counts source articles and new parts confirmed active by Gemini.

Article ID, SHA-256 and part numbers live in the store. A fresh runner can skip unchanged parts and resume interrupted uploads. Old parts are removed only after every replacement is active. Run one writer per store.

**Docker** · `docker build -t main.py .` then `docker run --rm --env-file .env main.py` runs the sync once.

**GitHub Actions** · The [workflow](.github/workflows/daily.yml) targets 00:00 UTC (07:00 Vietnam). Set the repository secret `API_KEY` and optionally the variable `STORE_NAME` before deploying. [Hosted runs](https://github.com/hoangphatnguyen1208/quartz-echo-71/actions/workflows/daily.yml) will attach `reports/last-run.json` as the `last-run` artifact.

## Local verification with Gemini

The [first run](docs/first-sync.json) added 35 articles. The [second run](docs/second-sync.json) picked up 11 more and skipped 24 unchanged articles. The [store audit](docs/store-audit.json) matched all 113 parts across 46 articles. Replaying the same second batch in read-only mode skipped all 35.

The [local web chat screenshot](docs/youtube-answer.png) shows Gemini answering “How do I add a YouTube video?” and citing the [YouTube guide](https://support.optisigns.com/hc/en-us/articles/360051014713-How-to-Use-YouTube-with-OptiSigns).

<details>
<summary>View the answer</summary>

![Gemini explains how to create and deploy a YouTube asset and links to the original support article](docs/youtube-answer.png)

</details>
