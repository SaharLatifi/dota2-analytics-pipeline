import requests
import pandas as pd
from dotenv import load_dotenv
import os
import sys
import time
from pathlib import Path
# Make 'extract' importable no matter how/from where this script is run
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from extract.utils.api_client import get_data


load_dotenv(Path(__file__).resolve().parents[2] / "dota2_dbt" / ".env")  # Load environment variables from .env file


# Match IDs are assigned when a game starts, so the newest finished matches are
# biased toward short games. Paging starts this many match IDs below the newest
# match to skip games that may still be in progress. Measured from the raw data
# (Nov 20 - Dec 7 2026): ~69,600 match IDs are issued per hour, so 250,000 is
# ~3.6 hours behind the newest match.
MATCH_ID_LAG = 250_000

# Max pages (~100 rows each) fetched per run. Kept close to how many matches
# load_match.py processes per run, so the match-detail backlog doesn't grow.
MAX_PAGES = 2

# Pause between page calls, to stay inside OpenDota's rate limit
PAGE_SLEEP_SECONDS = 1


def get_data_public_matches(less_than_match_id=None):

    base_url = os.getenv("OPENDOTA_BASE_URL")
    api_key = os.getenv("API_KEY")
    endpoint= "publicmatches"


    if not base_url:
        raise ValueError(
        "OPENDOTA_BASE_URL is missing from the environment variables"
    )

    # Without less_than_match_id OpenDota returns the ~100 newest public matches;
    # with it, the ~100 matches just below that match_id (used for paging backward)
    params = {}
    if less_than_match_id is not None:
        params["less_than_match_id"] = less_than_match_id

    public_matches_data = get_data(base_url, api_key, endpoint, params)

    if not public_matches_data:
        raise ValueError("OpenDota returned no public matches data.")

    if not isinstance(public_matches_data, list):
        raise TypeError(
            "Expected the public matches response to be a list."
        )

    return public_matches_data


def get_data_public_matches_paged(watermark, match_id_lag=MATCH_ID_LAG, max_pages=MAX_PAGES):
    # Sampled, lagged backward paging over /publicMatches:
    #   start_id = newest match_id - match_id_lag, then page down with less_than_match_id.
    # Stops on whichever comes first: max_pages, a page reaching the watermark,
    # an empty page, or a failed page call.
    # The watermark (max match_id already in raw) is only a stop condition — rows at or
    # below it are NOT filtered out; every row received is returned (raw is immutable,
    # dedup happens downstream in dbt).
    # Returns (rows, run_stats).

    # 1. Newest match_id. If this call fails there is nothing to keep, so let it raise.
    latest_matches = get_data_public_matches()
    latest_match_id = max(match["match_id"] for match in latest_matches)
    start_id = latest_match_id - match_id_lag

    run_stats = {
        "latest_match_id": latest_match_id,
        "match_id_lag": match_id_lag,
        "start_id": start_id,
        "watermark": watermark,
        "pages_fetched": 0,
        "rows_fetched": 0,
        "min_match_id": None,
        "max_match_id": None,
        "stop_reason": None,
    }

    # 2. Runs very close together: the lagged window is already loaded, skip
    if watermark is not None and start_id <= watermark:
        print(f"start_id {start_id} is at or below the watermark {watermark}, nothing new to page through")
        run_stats["stop_reason"] = "start_id_at_or_below_watermark"
        return [], run_stats

    # 3. Page backward from start_id
    rows = []
    less_than_match_id = start_id

    while True:
        if run_stats["pages_fetched"] >= max_pages:
            run_stats["stop_reason"] = "max_pages"
            break

        if run_stats["pages_fetched"] > 0:
            time.sleep(PAGE_SLEEP_SECONDS)

        try:
            page = get_data_public_matches(less_than_match_id)
        except ValueError:
            # api_client raises ValueError when OpenDota returns an empty response
            print(f"Empty page below match_id {less_than_match_id}")
            run_stats["stop_reason"] = "empty_page"
            break
        except Exception as e:
            # Keep the pages already fetched; they still get loaded
            print(f"Error fetching page below match_id {less_than_match_id}: {e}")
            run_stats["stop_reason"] = "page_error"
            break

        rows.extend(page)
        run_stats["pages_fetched"] += 1

        page_match_ids = [match["match_id"] for match in page]
        less_than_match_id = min(page_match_ids)

        # No watermark (first run / empty table): the page cap is the only stop condition
        if watermark is not None and less_than_match_id <= watermark:
            run_stats["stop_reason"] = "reached_watermark"
            break

    if rows:
        all_match_ids = [match["match_id"] for match in rows]
        run_stats["rows_fetched"] = len(rows)
        run_stats["min_match_id"] = min(all_match_ids)
        run_stats["max_match_id"] = max(all_match_ids)

    return rows, run_stats


if __name__ == "__main__":
    public_matches_data = get_data_public_matches()
    if public_matches_data:
        # Convert to DataFrame
        df_public_matches = pd.DataFrame(public_matches_data)
        print(df_public_matches.head())
