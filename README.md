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

**GitHub Actions** · The [daily job](.github/workflows/daily.yml) runs at 07:00 Vietnam time (00:00 UTC). Set the Actions secret `API_KEY` for the same Google project. The optional repository variable `STORE_NAME` defaults to `quartz-echo-71`. Open [run logs and artifacts](https://github.com/hoangphatnguyen1208/quartz-echo-71/actions/workflows/daily.yml) to download `last-run` or start a manual run. Select **Fetch articles without calling Gemini** to test the Docker scraper without a key.

## Local verification with Gemini

The [first run](docs/first-sync.json) added 35 articles. The [second](docs/second-sync.json) added 11 and skipped 24. A [read-only replay](docs/store-audit.json) skipped all 35. The [full English sync](docs/english-full-sync.json) added the remaining 353 articles. The [final audit](docs/english-full-audit.json) matched all 969 active parts across 399 articles by ID, hash, URL and part numbers.

The [local web chat screenshot](docs/youtube-answer.png) shows Gemini answering “How do I add a YouTube video?” and citing the [YouTube guide](https://support.optisigns.com/hc/en-us/articles/360051014713-How-to-Use-YouTube-with-OptiSigns).

<details>
<summary>View the answer</summary>

![Gemini explains how to create and deploy a YouTube asset and links to the original support article](docs/youtube-answer.png)

</details>
