import argparse
import os
import sys
from pathlib import Path
from dotenv import load_dotenv

# Make the ingestion package importable regardless of how this script is invoked
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from extract.get_data_public_matches import get_data_public_matches_paged
from read.read_public_matches import read_public_matches_watermark
from load.dlt_loader import load_to_snowflake
from load.load_match import main as load_match_details


def main(dry_run=False):
    # 1. Load environment variables
    load_dotenv(Path(__file__).resolve().parents[2] / "dota2_dbt" / ".env")

    pipeline_name = "dota2_public_matches_pipeline"
    schema_name = os.getenv("SNOWFLAKE_SCHEMA")
    table_name = os.getenv("SNOWFLAKE_PUBLIC_MATCHES_TABLE")

    if not schema_name:
        raise ValueError("SNOWFLAKE_SCHEMA is missing from the .env file")
    if not table_name:
        raise ValueError("SNOWFLAKE_PUBLIC_MATCHES_TABLE is missing from the .env file")

    # 2. Extract public matches: lagged backward paging, stopped by the page cap,
    # the watermark (max match_id already loaded), or an empty/failed page.
    # The watermark is only a stop condition; every row received is loaded.
    watermark = read_public_matches_watermark()
    public_matches_data, run_stats = get_data_public_matches_paged(watermark)

    print(f"Public matches run: {run_stats}")

    if dry_run:
        print("Dry run: skipping the load to Snowflake and the match-details pipeline")
        return

    if not public_matches_data:
        # start_id <= watermark (runs very close together), or the first page failed
        print(f"No public matches to load (stop reason: {run_stats['stop_reason']}), skipping the load")
        return

    # 3. Run the pipeline
    load_info = load_to_snowflake(
        pipeline_name,
        public_matches_data,
        schema_name,
        table_name,
        "append"
    )

    print(f"Load info: {load_info}")

    # 4. Chain into the match-details pipeline — it reads whatever's still
    # unprocessed in public_matches (including what was just loaded above)
    # directly from Snowflake, capped at 50 matches per run.
    load_match_details()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Load a lagged, page-capped sample of public matches")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Call the API and print the paging window and stop reason without loading to Snowflake",
    )
    args = parser.parse_args()
    main(dry_run=args.dry_run)
