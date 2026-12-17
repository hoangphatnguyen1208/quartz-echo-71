# Quartz Echo · OptiBot

OptiBot answers OptiSigns questions with [Gemini File Search](https://ai.google.dev/gemini-api/docs/file-search). The web app and CLI share a [prompt](system_prompt.txt), cite up to three articles and say when no source supports an answer.

[Daily job logs](https://github.com/hoangphatnguyen1208/quartz-echo-71/actions/workflows/daily.yml) · [Verified cloud run](https://github.com/hoangphatnguyen1208/quartz-echo-71/actions/runs/50110585509) · [Chat screenshot](docs/youtube-answer.png)

## Verified results

The 17 December 2026 [English import](docs/english-full-sync.json) covered **399 articles**. The [audit](docs/english-full-audit.json) found **969 active chunks** with no gaps or duplicates.

| Run | Articles checked | Added | Updated | Skipped | New chunks |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Initial import](docs/first-sync.json) | 35 | 35 | 0 | 0 | 100 |
| [Second local sync](docs/second-sync.json) | 35 | 11 | 0 | 24 | 13 |
| [GitHub Actions sync](docs/hosted-sync.json) | 35 | 0 | 0 | 35 | 0 |

## Run locally

In a Python 3.12 virtual environment, copy [.env.sample](.env.sample) to `.env` if needed. Set `API_KEY` to a [Google AI Studio key](https://aistudio.google.com/api-keys). Use the same Google project and `STORE_NAME` for indexing and chat.

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q               # Offline tests
python main.py --scrape-only      # Optional preview without an API key
python main.py                    # Create or update the index once
python chat.py "How do I add a YouTube video?"
python -m uvicorn web:app         # http://127.0.0.1:8000
```

Run the sync once in Docker using the same `.env` file.

```sh
docker build -t main.py .
docker run --rm --env-file .env main.py
```

## Daily updates

The [workflow](.github/workflows/daily.yml) is scheduled for **07:00 Vietnam time (00:00 UTC)**. Set the Actions secret `API_KEY`. The `STORE_NAME` variable defaults to `quartz-echo-71`. GitHub retains each `last-run` JSON artifact for 30 days. Manual runs can skip Gemini.

1. The job saves **35 English articles** as Markdown in `articles/`. It fetches the YouTube, screen pairing and playlist guides, then selects 32 more by most recent Zendesk update. Older articles stay indexed.
2. Chunks include the title and URL within 450 words. Splits favor paragraph boundaries and preserve code fences. File Search uses a 512-token whitespace limit with zero overlap.
3. The job compares IDs, SHA-256 hashes, URLs and part numbers. It uploads missing or changed chunks, then removes older versions once replacements are active. New stores use `gemini-embedding-2`.

<details>
<summary>Local web chat · How do I add a YouTube video?</summary>

The answer cites the [OptiSigns YouTube guide](https://support.optisigns.com/hc/en-us/articles/360051014713-How-to-Use-YouTube-with-OptiSigns).

![Gemini explains how to create and deploy a YouTube asset and links to the original support article](docs/youtube-answer.png)

</details>
