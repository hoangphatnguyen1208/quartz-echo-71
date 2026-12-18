"""One scheduled run. Fetch Markdown, synchronize the delta, then exit."""

import argparse
import json
import logging
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path

from dotenv import load_dotenv

logger = logging.getLogger(__name__)


def run(limit: int | None, scrape_only: bool) -> int:
    started_at = datetime.now(UTC).isoformat()
    logger.info(
        "Starting %s for %s",
        "Markdown export" if scrape_only else "sync",
        "all English articles"
        if limit is None
        else f"English articles (limit {limit})",
    )

    # Emit progress before loading the Gemini SDK and HTML parser on a cold start.
    import httpx
    from google.genai.errors import APIError

    from gemini import NETWORK_ERRORS, SetupError, find_store, make_client
    from scraper import ARTICLE_LOCALE, scrape
    from sync import SyncError, sync_articles

    report = {
        "started_at": started_at,
        "mode": "scrape-only" if scrape_only else "sync",
        "scope": "all" if limit is None else "limited",
        "locale": ARTICLE_LOCALE,
        "status": "failed",
    }
    try:
        with nullcontext() if scrape_only else make_client() as client:
            articles = scrape(limit)
            output = Path("articles")
            output.mkdir(exist_ok=True)
            logger.info("Writing Markdown files to %s/", output)
            for article in articles:
                (output / article.filename).write_text(
                    article.markdown, encoding="utf-8", newline="\n"
                )
            report["scraped"] = len(articles)
            logger.info("Saved %d Markdown articles in %s/", len(articles), output)
            if client is not None:
                logger.info("Looking up the Gemini File Search store")
                store = find_store(client, create=True)
                report.update(sync_articles(client, store, articles))
        report["status"] = "ok"
        if not scrape_only:
            logger.info(
                "Sync complete (%(added)d added, %(updated)d updated, "
                "%(skipped)d skipped, %(chunks_embedded)d new chunks)",
                report,
            )
        return 0
    except (SetupError, SyncError) as exc:
        report["error"] = str(exc)
    except APIError as exc:
        report["error"] = (
            f"Gemini API error {exc.code}. Check key, quota and API access."
        )
    except httpx.HTTPStatusError as exc:
        report["error"] = (
            f"{exc.request.url.host} returned HTTP {exc.response.status_code}."
        )
    except NETWORK_ERRORS as exc:
        report["error"] = f"Connection failed ({type(exc).__name__}). Retry the job."
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        # SDK exceptions may include request data. Keep secrets out of run artifacts.
        report["error"] = (
            f"Sync failed ({type(exc).__name__}). Check source data and output paths."
        )
    finally:
        report["finished_at"] = datetime.now(UTC).isoformat()
        Path("reports").mkdir(exist_ok=True)
        Path("reports/last-run.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )
        print(json.dumps(report), flush=True)
    return 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scrape-only",
        action="store_true",
        help="Save Markdown without calling Gemini",
    )
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument(
        "--limit", type=int, default=35, help="Number of articles (default: 35)"
    )
    scope.add_argument(
        "--all",
        dest="all_articles",
        action="store_true",
        help="Fetch all public English articles",
    )
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be positive")
    if not args.scrape_only:
        load_dotenv()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    raise SystemExit(run(None if args.all_articles else args.limit, args.scrape_only))
