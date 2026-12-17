# Quartz Echo · OptiBot

OptiBot answers OptiSigns support questions through Gemini File Search. The web app and CLI share the [system prompt](system_prompt.txt). Each answer cites up to three retrieved help articles. Without a verified source, the bot says it could not find an answer.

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

Each run saves 35 English articles under `articles/` by default. Three guides cover YouTube, screen pairing and playlists. The rest come from Zendesk in descending update order. Use `--limit 100` for a larger window. Articles outside the window stay indexed.

Each part repeats the title and article URL. We split Markdown at paragraph boundaries where possible, preserve fenced code and cap each part at 450 words. [Gemini File Search](https://ai.google.dev/gemini-api/docs/file-search) receives each part separately with a 512-word limit and zero overlap. The report counts changed source files and newly indexed parts confirmed active by Gemini. These counts describe the application’s chunks.

Article ID, SHA-256 and part numbers live in the store. A fresh runner can skip unchanged parts and resume interrupted uploads. Old parts are removed only after every replacement is active. Run one writer per store.

**Docker** · `docker build -t main.py .` then `docker run --rm --env-file .env main.py` runs the sync once.

**GitHub Actions** · [Daily workflow](.github/workflows/daily.yml) targets 00:00 UTC (07:00 Vietnam). Before publishing, set the repository secret `API_KEY` and optionally the variable `STORE_NAME`. After deployment, [workflow runs](https://github.com/hoangphatnguyen1208/quartz-echo-71/actions/workflows/daily.yml) include the `last-run` artifact. Locally, see `reports/last-run.json` for added, updated, skipped, file and chunk counts.

**Verification** · Ask the YouTube question above and check the citation against the [YouTube guide](https://support.optisigns.com/hc/en-us/articles/360051014713-How-to-Use-YouTube-with-OptiSigns). This source-only checkout has no live AI Studio screenshot or hosted run.
