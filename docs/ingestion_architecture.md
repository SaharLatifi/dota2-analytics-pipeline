# Ingestion Architecture

How raw Dota 2 data gets from the OpenDota API into Snowflake, and why it's
built the way it is.

## Guiding principle: raw immutability

The ingestion layer has one job — **pull data and land it in Snowflake
exactly as received.** No cleaning, filtering, deduplication, or business
logic happens here; all of that is dbt's responsibility downstream. This
keeps the raw layer trustworthy: if a transformation turns out to be wrong,
it can always be rebuilt from source, because nothing was thrown away on
the way in.

## Data flow

```mermaid
flowchart LR
    A[OpenDota API] --> B["extract/<br/>one script per endpoint"]
    B --> C["load/<br/>one script per endpoint"]
    C --> D[(Snowflake · raw schema)]
    D -.read for match IDs.-> E["read/<br/>read_public_matches.py"]
    E -.feeds ids into.-> B
```

## Folder structure

```
ingestion/
├── extract/   # Talks to the OpenDota API only — knows nothing about Snowflake
│   ├── utils/api_client.py   # shared get_data(base_url, api_key, endpoint, params=None)
│   └── get_data_*.py         # one thin wrapper per endpoint
├── read/      # Reads FROM Snowflake (queries, not loads)
│   └── read_public_matches.py
└── load/      # Writes TO Snowflake
    ├── dlt_loader.py         # shared load_to_snowflake(...)
    └── load_*.py             # one thin wrapper per endpoint
```

Each `extract`/`load` script is intentionally thin — all the actual HTTP and
Snowflake-loading logic lives once in `api_client.py` and `dlt_loader.py`.
Adding a new endpoint means writing a small wrapper, not new plumbing.

## Endpoints and write modes

| Data | Snowflake table | Write mode | Why |
|---|---|---|---|
| Heroes, constants | `raw.heroes`, `raw.constants_*` | `replace` | Small, slow-changing reference data — each run should just reflect "whatever the API says right now." |
| Public matches, match detail | `raw.public_matches`, `raw.matches` | `append` | Match data accumulates over time and must preserve history, including cases where the same match is re-fetched with different data later. |

## Constants: one endpoint, many resources

`/constants/{resource}` isn't one dataset — it's a family of small lookup
tables (`game_mode`, `lobby_type`, `region`, `items`, ...), all served by
the same OpenDota endpoint with a different `resource` name in the path.
Rather than writing a separate extract/load script per resource,
`get_data_constants(resource_name)` takes the resource name as a parameter,
and `load_constants.py` loops over an array of resource names
(`['game_mode', 'lobby_type', 'region', 'items']`), calling extract + load
once per resource so each one lands in its own table —
`raw.constants_game_mode`, `raw.constants_lobby_type`, and so on.

## The matches pipeline

This is the most complex part of the ingestion layer, so it's worth
explaining the reasoning.

**The problem:** `/publicMatches` only returns ~100 public matches per
call — the most recent ones, or with `less_than_match_id`, the ones just
below a given `match_id`. There's no way to query "matches since date X,"
and millions of matches are played between runs, so the data is a sample
by design. To get full detail for any match, each `match_id` needs its own
call to `/matches/{match_id}`.

**Pulling the sample (`load_public_matches.py`):**
1. Call `/publicMatches` with no parameters and take the newest
   `match_id`.
2. Start `MATCH_ID_LAG` match IDs below it (250,000, ~3.5–5 hours at the
   measured ~69,600 IDs/hour). Match IDs are assigned when a game starts,
   so the newest finished matches are biased toward short games; skipping
   this window lets long games that started at the same time finish too.
3. Page backward with `less_than_match_id`, each page starting below the
   previous page's smallest `match_id`, with a short sleep between calls.
4. Stop at whichever comes first: `MAX_PAGES` pages (2, ~200 matches —
   about what the match-detail step processes per run), a page reaching
   the watermark (the highest `match_id` already in `raw.public_matches`),
   an empty page, or a failed page call. Pages already fetched are still
   loaded if a later page fails.
5. Append every row received to `raw.public_matches`. The watermark is only
   a stop condition: rows at or below it are not filtered out (duplicates
   are removed in dbt), and it doesn't mean coverage is complete. If the
   lagged start is already at or below the watermark (two runs very close
   together), the run logs it and skips the load.
6. Chain into the match-detail step below.

`MATCH_ID_LAG`, `MAX_PAGES` and `PAGE_SLEEP_SECONDS` are constants in
`get_data_public_matches.py`. Each run prints the latest `match_id`, lag,
start `match_id`, watermark, pages and rows fetched, the `match_id` range
and the stop reason. `--dry-run` does the API paging and prints those
without writing to Snowflake.

**Match detail (`load_match.py`):**
1. Each batch of matches pulled from `/publicMatches` is tracked in a
   control table, `raw.control_match_processing_status` — one row per match
   per batch, recording whether it's been successfully loaded into
   `raw.matches` yet. `read_public_matches.py` queries `raw.public_matches`
   joined against this control table and returns the rows that are still
   pending or previously failed: never-tried rows first, then retries,
   newest batch first, up to 200 per run. A row is retried at most 3 times.
2. For each of those rows, fetch `/matches/{match_id}` and load the result
   into `raw.matches`.
3. Mark the row `success` or `failed` back in the control table, so one
   failure never stops the rest of the batch.

**One API call, many tables:** `/matches/{match_id}` returns a large
nested payload, and dlt splits every nested list into its own child table
— `raw.matches__players`, `raw.matches__radiant_gold_adv`, plus roughly
two dozen more (teamfights, objectives, picks/bans, per-player logs for
gold/XP/purchases/wards/kills over time, etc.). Ingestion loads all of
them as-is, unfiltered, per the raw-immutability principle above — which
table gets carried into staging is a separate, later decision documented
in the [STTM](./sttm_raw_to_staging.xlsx).

**The non-obvious design choice:** progress is tracked by dlt's row-level
`_dlt_id`, not by `match_id`. Since `raw.public_matches` is append-only, the
same `match_id` can appear multiple times across batches — tracking by
`_dlt_id` means each occurrence gets its own retry, so a match that comes
back incomplete (e.g. `duration: 0`, not yet parsed) will naturally get
re-fetched the next time it shows up, rather than being silently skipped
because "that `match_id` was already done."

## Status

Ingestion for heroes, constants, public matches, and match detail is built
and working. Runs are started manually; orchestration (Airflow) is not in
this version.
