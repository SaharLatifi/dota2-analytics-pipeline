# 🎮 Dota 2 Analytics Pipeline

An end-to-end analytics project on Dota 2 match data. Matches and heroes are pulled from the OpenDota API with Python and dlt, loaded into Snowflake, modeled with dbt, and shown in a Power BI dashboard on matches, heroes and player engagement. The data is a sample of public matches (see [About This Data](#-about-this-data)).

**Stack:** Python · dlt · Snowflake · dbt Fusion · Power BI · Airflow (planned)

**[View the live dashboard](https://app.fabric.microsoft.com/view?r=eyJrIjoiNWM3YTk0OTItZmIwNC00YTY3LTk3NDctZTQzZDUxNWFhYjI4IiwidCI6IjM2Zjk5MzhhLTBiZjQtNGQ4OC1hNTYwLTJiMDdiYThmMGMzNCJ9&pageName=f93a031bd6a88a294261)** · **[View the dbt docs](https://saharlatifi.github.io/dota2-analytics-pipeline/)**

## 📑 Contents

- [Data Source](#-data-source)
- [Architecture](#️-architecture)
- [Data Model](#️-data-model)
- [ETL Flow](#-etl-flow)
- [Data Quality](#-data-quality)
- [Business Questions & Key Metrics](#-business-questions--key-metrics)
- [Dashboard](#-dashboard)
- [About This Data](#-about-this-data)
- [dbt Features Used](#-dbt-features-used)
- [Design Decisions and Trade-offs](#-design-decisions-and-trade-offs)
- [Status](#-status)
- [Backup & Restore](#-backup--restore)
- [Setup](#️-setup)
- [Credits](#-credits)

## 📡 Data Source

**[OpenDota API](https://docs.opendota.com/)** — a free, community-built API
providing Dota 2 match, player, and hero data. No authentication required
for basic use.

Key endpoints used:
| Endpoint | Purpose |
|---|---|
| `/heroes` | Hero reference data → `dim_hero` |
| `/publicMatches` | Picks which match IDs to load (paged backward with `less_than_match_id`) → `raw.public_matches` |
| `/matches/{match_id}` | Full match and player detail → `fct_match`, `fct_match_player`, `fct_match_side_performance`, `dim_player` |
| `/constants/{resource}` | Lookup data (game_mode, lobby_type, region, items) → `dim_game_mode`, `dim_lobby_type`, `dim_region`, `dim_item` |

## 🏗️ Architecture

| Layer | Tool | Role |
|---|---|---|
| Ingestion | Python + [dlt](https://dlthub.com/) | Pulls data from the OpenDota API into Snowflake |
| Raw · Bronze | ❄️ Snowflake | Landing zone: data exactly as the API sent it |
| Staging · Silver | dbt Fusion on ❄️ Snowflake | Cleaned and typed, plus snapshots for hero and item history |
| Marts · Gold | dbt Fusion on ❄️ Snowflake | Facts and dimensions for the dashboard |
| Orchestration | Airflow (planned) | Will run ingestion → dbt build in sequence. For now, both are run by hand |

```mermaid
flowchart LR
    API["OpenDota API<br/>matches · match details<br/>heroes · constants"]

    subgraph ING["Ingestion · Python + dlt"]
        DLT["dlt pipelines<br/>matches: append<br/>heroes & constants: replace"]
    end

    subgraph SF["Snowflake"]
        RAW[("🥉 RAW · Bronze<br/>landing zone")]
        STG[("🥈 STAGING · Silver<br/>clean & typed")]
        MART[("🥇 MARTS · Gold<br/>facts & dimensions")]
    end

    PBI["Power BI<br/>dashboard"]
    AF["Airflow<br/>orchestration (planned)"]

    API --> DLT --> RAW
    RAW -- "dbt Fusion" --> STG
    STG -- "dbt Fusion" --> MART
    MART --> PBI

    AF -.-> DLT
    AF -.-> SF
```

## 🗂️ Data Model

**Dimensions**
- `dim_hero` — from `/heroes` (SCD Type 2 — keeps history of role/attribute changes across patches)
- `dim_item` — from `constants_items` (SCD Type 2 — keeps history of cost/stat changes across patches; not yet wired to a fact table)
- `dim_role` — hero role classifications (Carry, Support, Nuker, etc.)
- `dim_game_mode` — from `constants_game_mode`
- `dim_lobby_type` — from `constants_lobby_type`
- `dim_region` — from `constants_region`
- `dim_side` — Radiant / Dire, a small seeded dimension
- `dim_rank_bracket` — Herald through Immortal, a small seeded dimension (built, not used in the dashboard)
- `dim_dates` — generated date spine; Power BI joins it to the facts on `match_date = date_day`, and `dq_daily_match_volume` uses it to find days with no matches
- `dim_player` — one row per known account_id, built from match history (first/last seen, most-played hero)

All dimensions are SCD Type 1 except `dim_hero` and `dim_item`, which are
SCD Type 2, built from dbt snapshots (see [Design Decision 6](#dd-6)).
`bridge_hero_role` is also built from a snapshot, so it keeps role history too.

**Bridge**
- `bridge_hero_role` — resolves the many-to-many between heroes and roles

**Facts**
- `fct_match` — one row per match. Incremental: removes repeat loads of the same match and keeps the newest one (see [Design Decision 3](#dd-3))
- `fct_match_player` — one row per player per match. Inner-joins `fct_match` on the staging match ID, so only player rows from the match load that `fct_match` kept get in. Also carries its own copies of `region_id`, `lobby_type_id`, `game_mode_id`, `match_date`, `patch` and `side_id`/`is_winner`, so it can relate to those dimensions directly, plus `duration_min`/`is_zero_duration` for per-minute metrics (see [Design Decision 8](#dd-8))
- `fct_match_side_performance` — one row per side per match: tower and barracks status decoded from the raw bitmasks, kill count, win/loss. Built from `fct_match`, so it inherits its dedupe, and has the same dimension keys as `fct_match_player`
- `fct_player_activity_streak` — one row per run of consecutive days a player played at least one match, built from `fct_match_player` with a gaps-and-islands pattern. Private-profile players are excluded. It's a full rebuild each run (not incremental), because a streak can span several load batches
- `fct_match_gold_advantage` — planned, not built; `stg_matches__match_gold_advantage` exists in staging (Radiant's gold lead by minute), but no mart model uses it yet

### Fact Table Grains

The grain is what one row represents. Keeping each fact at one clear grain is what stops measures from being double-counted when they are summed.

| Fact Table | Grain (1 row per...) | Surrogate Key (hashed from) | Load |
|---|---|---|---|
| `fct_match` | 1 match | `match_id` ← `source_match_id` (after dedupe) | Incremental (merge) |
| `fct_match_side_performance` | 1 side per match (2 rows/match) | `match_performance_team_id` ← `match_id` + `'1'`/`'2'` | Incremental (merge) |
| `fct_match_player` | 1 player per match (10 rows/match) | `match_player_id` ← `match_id` + `player_slot` | Incremental (merge) |
| `fct_player_activity_streak` | 1 streak of consecutive play days per player | `player_activity_streak_id` ← `player_id` + `streak_start_date` | Full rebuild |

`match_player_id` is hashed from `player_slot`, not `account_id`. `account_id` is null for every private-profile player, so a match with several private players would put their rows on the same key. `player_slot` is always unique within a match.

### Entity-Relationship Diagram

How the facts relate to the dimensions in the mart layer. Only keys are shown here; the full diagram with columns and notes is in [docs/erd.md](docs/erd.md).

```mermaid
erDiagram
    fct_match ||--|{ fct_match_player : "match_id (10 per match)"
    fct_match ||--|{ fct_match_side_performance : "match_id (2 per match)"

    dim_side ||--o{ fct_match : "winner_side_id"
    dim_side ||--o{ fct_match_player : "side_id"
    dim_side ||--o{ fct_match_side_performance : "side_id"

    dim_lobby_type ||--o{ fct_match : "lobby_type_id"
    dim_game_mode ||--o{ fct_match : "game_mode_id"
    dim_region ||--o{ fct_match : "region_id"
    dim_dates ||..o{ fct_match : "match_date (Power BI)"

    dim_lobby_type ||--o{ fct_match_player : "lobby_type_id"
    dim_game_mode ||--o{ fct_match_player : "game_mode_id"
    dim_region ||--o{ fct_match_player : "region_id"
    dim_dates ||..o{ fct_match_player : "match_date (Power BI)"

    dim_player ||--o{ fct_match_player : "player_id"
    dim_player ||--o{ fct_player_activity_streak : "player_id"
    dim_dates ||..o{ fct_player_activity_streak : "streak_start_date (Power BI)"

    dim_hero ||--o{ fct_match_player : "hero_id (version at match start)"
    dim_hero ||--o{ bridge_hero_role : "hero_id"
    dim_role ||--o{ bridge_hero_role : "role_id"
```

`fct_match_side_performance` also links to `dim_lobby_type`, `dim_game_mode` and `dim_region` (left out above to keep the diagram readable). Solid lines are checked by dbt `relationships` tests. Dashed lines are the `dim_dates` links, which exist only in the Power BI model; `fct_match_side_performance.match_date` isn't linked to `dim_dates`. `fct_match_player.hero_id` points to the hero version that was valid when the match started. `dim_item` and `dim_rank_bracket` aren't linked to a fact yet.

## 🔄 ETL Flow

Three layers: **raw** (landed as-is from the API) → **staging** (cleaned,
renamed, typed) → **mart** (the dimensional model above, ready for
reporting).

The source-to-target mappings for each step are in `docs/`:
- [sttm_raw_to_staging.xlsx](docs/sttm_raw_to_staging.xlsx)
- [sttm_staging_to_mart.xlsx](docs/sttm_staging_to_mart.xlsx)

### dbt lineage

![dbt lineage graph](docs/dbt-lineage.png)

Sources (SRC) flow through staging models and snapshots (SNP) into the marts and data quality models. Unit tests show as TST. The full, interactive lineage is in the [dbt docs](https://saharlatifi.github.io/dota2-analytics-pipeline/).

## ✅ Data Quality

Data quality is checked in two ways: dbt tests that run on every build, and data quality models that feed the **Data Quality & Reliability** page of the dashboard.

### dbt tests

- **Generic tests** at the source, staging, snapshot and mart layers: `not_null`, `unique`, `relationships`, `accepted_values`, and from `dbt_utils`: `accepted_range`, `expression_is_true`, `unique_combination_of_columns`, `not_null_proportion`. Some rules are tested at more than one layer on purpose (see [Design Decision 7](#dd-7)).
- **Singular test:** `assert_ten_players_per_match` checks that every raw match has exactly 10 player rows.
- **Unit tests** on the logic that's easy to get wrong:
  - `fct_match`: the zero-duration flag and the duration buckets
  - `fct_player_activity_streak`: consecutive days, a gap between days, a one-day streak, and several matches on the same day
- **Known source issues are warnings, not failures.** The source sends hero ID `0` for some player rows, and some matches don't have 10 player rows. These tests use `severity: warn`, so they're reported on every run but don't stop the build. The rows are handled downstream (Unknown hero, matches without 10 players filtered out in staging).
- **Failing rows are saved.** `+store_failures: true` writes the failing rows of each test to a table in the `test_failures` schema, so they can be queried after the run.
- **Test results are logged.** An `on-run-end` hook (`macros/log_test_results.sql`) appends one row per test (status, failures, run time, model tested) to `DATA_QUALITY.dq_test_results` after every build. `dq_dbt_test_results_latest` keeps only the latest run for the dashboard.

### Data quality models

All in `models/marts/data_quality/`, rebuilt on every run:

| Model | What it checks |
|---|---|
| `dq_daily_match_volume` | Matches per day against `dim_dates`. Flags days with no matches, and incomplete days with fewer matches than a share of the median day (`incomplete_day_threshold` variable, 50% by default) |
| `dq_completeness` | % populated for critical raw columns (match ID, start time, duration, hero ID, account ID), and whether missing values are expected (private profiles) or a gap. Built from a list of columns with the `dq_completeness` macro |
| `dq_duplicate_by_source` | Rows loaded more than once in staging matches and match players, before the fact models remove them. Built with the `dq_duplicate_summary` macro |
| `dq_dbt_test_results_latest` | dbt test results from the latest run, by model |

Zero-duration matches are flagged in `fct_match` (`is_zero_duration`) and shown on the same page (see [Design Decision 10](#dd-10)).

## 📈 Business Questions & Key Metrics

The dashboard answers aggregate questions about matches, heroes and the players seen in the sampled matches. Player metrics count identifiable accounts only (private profiles excluded). Zero-duration matches are kept but excluded from duration and per-minute metrics.

| Business question | Key metrics | Page |
|---|---|---|
| How many players are active, and how many are new vs returning? | DAU / WAU, stickiness (latest-day DAU ÷ WAU), new vs returning players | Overview, Player Analytics |
| Do players come back after they are first seen? | Week 1 retention, daily retention cohorts (share of a first-seen cohort active N days later) | Overview, Player Analytics |
| How much do players play? | Matches per player, players by matches played, play streaks (2+ consecutive days) | Overview, Player Analytics |
| When are matches played? | Match volume by day of week and start hour (UTC) (follows pipeline run times in this sample) | Match Outcomes |
| Which heroes are popular, and which win? | Pick rate (hero appearances ÷ matches), win rate (wins ÷ appearances; the pick rate vs win rate chart shows heroes with 50+ appearances) | Overview, Match Outcomes |
| Does the Radiant side have an advantage? | Radiant win rate, overall and by match duration | Overview, Match Outcomes |
| How long are matches? | Average duration, duration distribution | Overview, Match Outcomes |
| How does player performance trend over time? | Average KDA, GPM and XPM per player-match | Overview, Player Analytics |


## 📊 Dashboard

**[View the live report](https://app.fabric.microsoft.com/view?r=eyJrIjoiNWM3YTk0OTItZmIwNC00YTY3LTk3NDctZTQzZDUxNWFhYjI4IiwidCI6IjM2Zjk5MzhhLTBiZjQtNGQ4OC1hNTYwLTJiMDdiYThmMGMzNCJ9&pageName=f93a031bd6a88a294261)** · built in Power BI on the dbt marts (Import mode)

| Page | What it shows |
|---|---|
| **Overview** | Headline KPIs (matches, WAU, stickiness, Week 1 retention, Radiant win rate, most picked hero) and a switchable trend chart |
| **Match Outcomes & Gameplay** | When matches are played, how long they last, Radiant win rate by duration, hero pick rate vs win rate |
| **Player Analytics & Engagement** | Activity trends, new vs returning players, play streaks, players by matches played, daily retention cohorts |
| **Data Quality & Reliability** | Daily match volume with incomplete and no-match days, duplicate rows, zero-duration matches, column completeness, and dbt test results from the latest run (by model, plus warnings and failures) |

![Overview](report/images/overview.png)
![Match Outcomes](report/images/match_outcomes.png)
![Player Analytics](report/images/player.png)
![Data Quality](report/images/dq.png)



## 📋 About This Data

**What the data is.** A sample of 3,940 public matches (39,400 player rows) collected from the OpenDota API between Nov 20 and Dec 13, 2026. The window is short because the project runs on a Snowflake trial account.

**How to read it.** All figures describe this sample, not the full Dota 2 player base. The project demonstrates the pipeline, the dimensional model, the measures and the data quality checks, not conclusions about the game.

**Collection timing.** The API returns recent matches at the time of each run, so which matches are captured depends on when ingestion runs. Time-of-day and day-of-week patterns reflect collection times as well as play times.

**Known limitations.**
- 509 matches (12.9%) have no hero data (the source sends hero ID 0 for all 10 slots). They map to the Unknown hero (`-1`) in `dim_hero` and are excluded from hero metrics.
- Players with private profiles have no `account_id`. They are kept in match and hero stats but excluded from player metrics (DAU, WAU, retention, streaks).
- Matches with zero duration are kept and flagged (`is_zero_duration`), and excluded from duration and per-minute metrics (GPM, XPM, KDA).
- Hero win rates are noisy for heroes with few appearances, so the pick rate vs win rate chart only shows heroes with 50+ appearances.
- Data gaps: 6 days had no pipeline run (including the Dec 3–8, 2026 gap), and 5 more days are incomplete (below 50% of a typical day). Daily trends drop on those days, and last-7-day metrics (such as stickiness) are skewed when the selected range includes them. Both are flagged on the Data Quality page.
- Match duration bias: loads before Dec 9, 2026 sampled the newest match IDs, which over-represented short matches, so the overall average duration (~16 min) is lower than typical Dota 2 games. Ingestion now pages backward from a lagged match ID, and new loads average ~36 min.


## 📚 dbt Features Used

| Feature | Where |
|---|---|
| Sources & refs | `models/staging/master-data/_source.yml`, `models/staging/matches/_source.yml` (raw tables in `DOTA2_RAW.raw`) |
| Seeds | `seeds/seed_rank_tier.csv`, `seeds/seed_side.csv` → `stg_master_data__rank_bracket`, `stg_master_data__side` |
| Materializations by layer | `dbt_project.yml`: staging as views, marts as tables, each mart folder in its own schema (`master_data`, `matches`, `data_quality`) |
| Ephemeral models | `stg_master_data__heroes`, `stg_master_data__heroes_roles`, `stg_master_data__items` (they only feed the snapshots) |
| Snapshots (SCD Type 2, `check` strategy) | `snapshots/scd_master_data_heroes.yml`, `scd_master_data_heroes__roles.yml`, `scd_master_data_items.yml` → `dim_hero`, `bridge_hero_role`, `dim_item` |
| Incremental models (`merge`, `on_schema_change='sync_all_columns'`, filtered on `dlt_load_id` with `is_incremental()`) | `fct_match`, `fct_match_player`, `fct_match_side_performance` |
| Custom macro override | `macros/generate_schema_name.sql`: uses the custom schema name as is, without the target schema prefix |
| Custom macros | `dq_completeness`, `dq_duplicate_summary`: generate the data quality SQL from a list of tables and columns, looped with Jinja in the model |
| Hooks | `on-run-end` in `dbt_project.yml` calls `log_test_results`, which appends every test result of the run to `DATA_QUALITY.dq_test_results` |
| Project variables | `dbt_project.yml`: `incomplete_day_threshold` (read with `var()` in `dq_daily_match_volume`), and the database, schema and table for the test-results log |
| Packages | `dbt_utils`: `generate_surrogate_key` for every surrogate key, `date_spine` for `dim_dates`, plus its generic tests |
| Generic tests | Each model's own `.yml`: `not_null`, `unique`, `relationships`, `accepted_values`, and from `dbt_utils`: `accepted_range`, `expression_is_true`, `unique_combination_of_columns`, `not_null_proportion`; some scoped with `where` (e.g. to skip Unknown rows or non-current snapshot versions) |
| Singular tests | `tests/singular/assert_ten_players_per_match.sql` (`severity: warn`) |
| Unit tests | `fct_match.yml` (zero-duration flag, duration buckets), `fct_player_activity_streak.yml` (4 streak cases) |
| Stored test failures | `+store_failures: true` for all tests, failing rows saved to the `test_failures` schema |
| Documentation | Model and column descriptions in each model's `.yml`, published as [dbt docs](https://saharlatifi.github.io/dota2-analytics-pipeline/) on GitHub Pages |

## 🧭 Design Decisions and Trade-offs

The main choices I made in this project, why I made them, and what they cost.

| # | Decision | Why | Trade-off |
|---|---|---|---|
| <a id="dd-1"></a>1 | The raw layer keeps data exactly as it comes from the API. No filtering, cleaning or removing duplicates when loading. All of that happens in dbt. | Raw data is the record of what the API sent. If I drop something while loading, it's gone for good. Logic in dbt can be changed and run again. | Raw has duplicates and keeps growing, so every model that reads it has to deal with duplicates. |
| <a id="dd-2"></a>2 | Ingestion takes a sample of public matches, not every match. Each run starts a little behind the newest match and fetches up to 2 pages (about 200 matches). | Starting from the newest matches gave mostly short games, because longer games weren't finished yet. About 200 matches is what the loader can get details for in one run. | Some matches are never loaded. If a run fails, the next run gets a new batch instead of the same one. Since the data is a sample, ingestion is not idempotent by nature, and that's fine for this project. |
| <a id="dd-3"></a>3 | Idempotency is handled in dbt: duplicate matches are removed, keeping the newest load of each match, so a match loaded more than once is counted once. | A run can fail after loading a match but before marking it done in the control table, so the next run loads it again. It must not be counted twice. | — |
| <a id="dd-4"></a>4 | `dim_player` has an "unknown" row (`player_id = '-1'`, `account_id` null, `is_anonymous = true`) for players with private profiles. It's added with `UNION ALL` in `dim_player.sql`, the same way as the unknown rows in every other dimension. | OpenDota doesn't give `account_id` for private profiles. The unknown row keeps every fact row linked to a player, so no data is lost. Using the same pattern everywhere keeps the dimensions consistent. | All private players become one "player", so they're left out of player counts and their stats can't be told apart. |
| <a id="dd-5"></a>5 | Heroes and roles are linked through a bridge table, `bridge_hero_role` (one row per hero and role). Built in the model, not used in the dashboard yet. | Heroes and roles are many-to-many: one hero has several roles (Anti-Mage is a Carry, Escape and Nuker), and each role belongs to many heroes. A bridge table is the standard way to model a many-to-many relationship. | A hero counts under each of its role tags, so role numbers can be compared but not added up. Role analysis would need distinct counts so totals aren't inflated. |
| <a id="dd-6"></a>6 | `dim_hero` and `dim_item` keep history (SCD Type 2), built with dbt snapshots using the `check` strategy. Other dimensions overwrite old values (SCD Type 1). | Heroes and items change with game patches, so history keeps each version and when it was valid. The API has no "last updated" field, so `check` compares the columns and saves a new version only when one of them changes. | Without a "last updated" time, a change is dated when the pipeline saw it, not when it really happened. History also only goes back to the first pipeline run. |
| <a id="dd-7"></a>7 | Some tests repeat across layers. For example, hero ID is tested for uniqueness in staging, in the snapshot and in `dim_hero`. | This is a learning project. I kept the extra tests on purpose, to see where a snapshot can break and catch it at each layer. | More compute and longer builds. In a real project you'd usually test each rule once, where it can first break. |
| <a id="dd-8"></a>8 | Fact tables are never linked to each other. Each fact has its own copy of the keys for the conformed dimensions (date, region, lobby type, game mode), the dimensions all facts share, so every fact links to them directly. | Facts have different grains (one row per match, per side, per player), so joining them repeats rows and double-counts totals. Linking each fact straight to the conformed dimensions lets one slicer, like the date, filter all facts the same way. | The same columns are repeated across fact tables, so they must stay consistent. |
| <a id="dd-9"></a>9 | Tower and barracks status is decoded in dbt. The raw bitmask numbers become clear true/false columns (like `top_tier_1`), using Snowflake's `GETBIT`. Built in the model, not used in the dashboard yet. | DAX can't decode bits easily or quickly. Doing it once in SQL is cheaper, and report users see clear column names instead of numbers. | The tower order is written into the SQL. If the game ever changes it, the columns would show the wrong towers without any error, so the code would need updating. |
| <a id="dd-10"></a>10 | Zero-duration matches are kept and flagged (`is_zero_duration`), not deleted. | They still count as matches, but they break per-minute numbers, so they're tracked as a data quality issue. | Every duration-based measure (duration, GPM, XPM, KDA) has to leave them out. If one forgets, the averages are wrong. |
| <a id="dd-11"></a>11 | The dashboard uses WAU instead of MAU. Stickiness is the latest day's DAU divided by WAU over the last 7 days. WAU stays blank until there are 7 full days of data. | The data covers less than a month (Nov 20 – Dec 13), so a 30-day MAU would never have a full month. Using metrics the data can support keeps the numbers honest. | A 7-day window is short, so stickiness can swing a lot from one day to the next. |


## 🚧 Status

- **Done:** ingestion (Python + dlt) with sampled incremental loading and a control table; dbt model (staging, snapshots, incremental facts); safe re-runs (dedupe in dbt, see [Design Decision 3](#dd-3)); generic, singular and unit tests; data quality models and test-result logging; Power BI dashboard (4 pages); Snowflake backup and restore
- **Not in this version:** Airflow orchestration, CI with GitHub Actions

The project ran on a Snowflake trial account, so the data stops at Dec 13, 2026. The raw data is backed up (see below).

## 💾 Backup & Restore

The project runs on a Snowflake trial account, and raw data can't be pulled from the API again once it's gone. Raw tables and dbt snapshots are backed up to Parquet files with a manifest (row counts, column types, checksums), and a restore script loads them back and checks each table against the backup. See [docs/backup_restore.md](docs/backup_restore.md).

## ⚙️ Setup

### Prerequisites
- Python 3.10+
- A Snowflake account (a free trial works)
- [dbt Fusion](https://docs.getdbt.com/docs/fusion/install-fusion)
- Power BI Desktop (optional, to open the report)

### 1. Clone and install
```bash
git clone https://github.com/SaharLatifi/dota2-analytics-pipeline.git
cd dota2-analytics-pipeline
python -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Configure the environment
Copy the example environment file and fill in your Snowflake account (`HOST`), username and password. The other values are the defaults this project uses:
```bash
cp dota2_dbt/.env.example dota2_dbt/.env
```

### 3. Create the Snowflake objects
In a Snowflake worksheet, run these two scripts in order. They create the `DOTA2_RAW`, `DOTA2_STAGING` and `DOTA2_MART` databases and their schemas, and the `raw.control_match_processing_status` control table:
- `sql/setup/01-create-database-and-schema.sql`
- `sql/setup/02-create-raw-tables.sql`

### 4. Configure the dbt profile
Add a `dota2_dbt` profile to `~/.dbt/profiles.yml`:
```yaml
dota2_dbt:
  target: dev
  outputs:
    dev:
      type: snowflake
      account: "{{ env_var('DESTINATION__SNOWFLAKE__CREDENTIALS__HOST') }}"
      user: "{{ env_var('DESTINATION__SNOWFLAKE__CREDENTIALS__USERNAME') }}"
      password: "{{ env_var('DESTINATION__SNOWFLAKE__CREDENTIALS__PASSWORD') }}"
      role: ACCOUNTADMIN
      warehouse: COMPUTE_WH
      database: DOTA2_STAGING
      schema: STAGING
      threads: 16
```

### 5. Load the raw data
Load the reference data first, then the matches. `load_public_matches.py` also loads the match details at the end, so there's no separate matches step:
```bash
python ingestion/load/load_heroes.py
python ingestion/load/load_constants.py
python ingestion/load/load_public_matches.py
```

### 6. Build the dbt models
The profile reads the Snowflake credentials from environment variables, so load `.env` into the shell first:
```bash
cd dota2_dbt
set -a; source .env; set +a
dbt deps
dbt build
```

### 7. Open the dashboard
Open `report/dota2_dashboard.pbip` in Power BI Desktop, point the Snowflake connection to your account and refresh, or use the [live report](https://app.fabric.microsoft.com/view?r=eyJrIjoiNWM3YTk0OTItZmIwNC00YTY3LTk3NDctZTQzZDUxNWFhYjI4IiwidCI6IjM2Zjk5MzhhLTBiZjQtNGQ4OC1hNTYwLTJiMDdiYThmMGMzNCJ9&pageName=f93a031bd6a88a294261).

## 🙏 Credits

- Juggernaut fan art in the dashboard: ["JUGGERNAUT DOTA 2 Chibi style"](https://www.deviantart.com/virtualman209/art/JUGGERNAUT-DOTA-2-Chibi-style-377303523) by [VirtualMan209](https://www.deviantart.com/virtualman209) on DeviantArt
- Match and hero data from the [OpenDota API](https://www.opendota.com/)
- Dota 2 and the Dota 2 logo are trademarks of Valve Corporation.