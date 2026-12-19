# 🎮 Dota 2 Analytics Pipeline

An end-to-end analytics project on Dota 2 match data. Matches, players and heroes are pulled from the OpenDota API with Python and dlt, loaded into Snowflake, modeled into a dimensional schema with dbt, and shown in a Power BI dashboard.

The model answers questions about the player population, matches and hero balance, such as engagement, retention, win rates and match patterns, rather than following individual players.

**Stack:** Python · dlt · Snowflake · dbt Fusion · Power BI · Airflow (planned)

**[View the live dashboard](https://app.fabric.microsoft.com/view?r=eyJrIjoiNWM3YTk0OTItZmIwNC00YTY3LTk3NDctZTQzZDUxNWFhYjI4IiwidCI6IjM2Zjk5MzhhLTBiZjQtNGQ4OC1hNTYwLTJiMDdiYThmMGMzNCJ9&pageName=f93a031bd6a88a294261)**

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
- `dim_rank_bracket` — Herald through Immortal, a small seeded dimension
- `dim_dates` — generated date spine (not yet joined from any fact — see Known Issues)
- `dim_player` — one row per known account_id, built from match history (first/last seen, most-played hero); rank is intentionally left out here — use `fct_match_player` for rank at the time of a match

All dimensions are SCD Type 1 except `dim_hero` and `dim_item`, which are
SCD Type 2 (see Design Decisions below for why).

**Bridge**
- `bridge_hero_role` — resolves the many-to-many between heroes and roles

**Facts**
- `fct_match` — one row per match
- `fct_match_player` — one row per player per match; also carries its own copies of `region_id`, `lobby_type_id`, `game_mode_id`, `match_date`, `patch`, and `side_id`/`is_winner` so it can relate to those conformed dimensions directly (see Design Decision #9)
- `fct_match_side_performance` — one row per side per match (tower/barracks status decoded from the raw bitmasks, kill count); same denormalized dimension keys as `fct_match_player`
- `fct_player_activity_streak` — one row per run of consecutive days a player played at least one match, built from `fct_match_player` with a gaps-and-islands pattern; private-profile players are excluded, and it's a full rebuild each run (not incremental) because a streak can span several load batches
- `fct_match_gold_advantage` — planned, not yet built; `stg_matches__match_gold_advantage` exists in staging (Radiant's gold lead by minute, per match) but no mart fact consumes it yet

### Fact Table Grains

The **grain** of a fact table is what exactly one row represents — getting
this wrong (or mixing grains in one table) is the single most common cause
of accidental double-counting in a star schema, since summing a measure
that's actually scoped to a smaller grain inflates it by however many rows
share that value.

| Fact Table | Grain (1 row per...) | Surrogate Key (hashed from) | Core Analytical Purpose |
|---|---|---|---|
| `fct_match` | 1 match | `match_id` ← `source_match_id` (post-dedup) | Match-level outcome and timing: duration, start time, first blood, `radiant_win`/`winner_side_id` |
| `fct_match_side_performance` | 1 side per match (2 rows/match) | `match_performance_team_id` ← `match_id` + `'1'`/`'2'` | Side-level objectives: decoded tower/barracks status, kill count, win/loss |
| `fct_match_player` | 1 player per match (10 rows/match) | `match_player_id` ← `match_id` + `player_slot` | Individual performance: kills, deaths, assists, GPM, XPM, damage, net worth |
| `fct_player_activity_streak` | 1 streak of consecutive play days per player | `player_activity_streak_id` ← `player_id` + `streak_start_date` | Player engagement: streak start/end, length in days, whether the streak is still current (`is_current`, as of the latest match date in the data) |

`match_player_id` is hashed from `player_slot`, not `account_id` —
`account_id` is null for every private-profile player, so a match with
multiple private-profile players would otherwise collapse their rows onto
the same key. `player_slot` is always unique per match regardless of
profile privacy, so it doesn't have that problem.

The full mart-layer ERD, built from the dbt models and their tests, is in [docs/erd.md](docs/erd.md).

## 🔄 ETL Flow

Three layers: **raw** (landed as-is from the API) → **staging** (cleaned,
renamed, typed) → **mart** (the dimensional model above, ready for
reporting).

The source-to-target mappings for each step are documented in `docs/`:
- `sttm_raw_to_staging.xlsx`
- `sttm_staging_to_mart.xlsx`

_dbt's auto-generated lineage graph will be added here once the mart layer
is complete._

## ✅ Data Quality

Checks run at the source, staging, snapshot, and mart layers: not-null,
uniqueness, `accepted_range`/`accepted_values`, `relationships`, and a few
business-rule checks specific to this data (see Design Decision #8 on why
some of these deliberately overlap across layers). `fct_match.sql`,
`fct_match_player.sql`, and `fct_match_side_performance.sql` now each have
their own schema `.yml` with a full set of tests — all currently passing.

### ⚠️ Known issues (found while syncing docs to the built models)

- **`fct_match_player.rank_bracket_id` doesn't actually match
  `dim_rank_bracket`'s key type.** `dim_rank_bracket.rank_bracket_id` is a
  hashed `TEXT` surrogate key, but `rank_bracket_id` on the fact is still a
  plain `1`-`8` number carried straight through from staging. A
  `relationships` test from the fact to the dimension can't pass as
  currently built. Needs a decision: hash `rank_bracket_id` to match, or
  stop hashing `dim_rank_bracket`'s small, fixed key set in the first
  place — same fix already applied to `dim_side`/`side_id` (see Design
  Decision table), just not yet applied here.
- **`fct_match.match_date` isn't joined to `dim_dates`.** `dim_dates` exists
  as a generated spine but nothing references it yet, so date-dimension
  attributes (`business_season`, `is_weekend`, etc.) aren't usable from any
  fact today. `match_date` is at least guaranteed non-null now — `fct_match`
  filters out any row where it's null before loading, rather than loading a
  bad row and only catching it via a test.
- **`fct_match_side_performance.radiant_tower_status_bitmask` /
  `radiant_barracks_status_bitmask`** keep that name on the Dire-side row
  too (the model unions two near-identical CTEs positionally) — holds the
  right value for each side, just a misleading column name worth renaming
  to something side-neutral.

Fixed since first found (see `docs/sttm_staging_to_mart.xlsx` for the
resolution detail on each): `fct_match_player` no longer silently drops
private-profile players (was an inner join on a pre-coalesced `account_id`
that could never match `dim_player`'s Unknown row; now a left join +
post-join coalesce); `fct_match.winner_side_id`, `fct_match_player.side_id`,
and `fct_match_side_performance.side_id` all resolve cleanly against
`dim_side.side_id` (was a hash/plain-int type mismatch; fixed by un-hashing
`dim_side.side_id` instead of hashing the fact-side columns);
`fct_match_player.match_player_id` no longer collides across
private-profile players in the same match (was hashed from `account_id`,
now from `player_slot`, which is unique per match regardless of profile
privacy).

See `docs/sttm_staging_to_mart.xlsx` (flagged orange) for the full detail
on the issues still open.

## 📈 Business Questions & Key Metrics

The model answers population-level questions about Dota 2 matches, players and heroes. Player metrics count identifiable accounts only (private profiles excluded). Zero-duration matches are kept but excluded from duration and per-minute metrics.

| Business question | Key metrics | Page |
|---|---|---|
| How many players are active, and how often do they return? | DAU / WAU, stickiness (latest-day DAU ÷ WAU), new vs returning players | Overview, Player Analytics |
| Do players come back after they are first seen? | Week 1 retention, daily retention cohorts (share of a first-seen cohort active N days later) | Overview, Player Analytics |
| How much do players play? | Matches per player, players by matches played, play streaks (2+ consecutive days) | Overview, Player Analytics |
| When are matches played? | Match volume by day of week and start hour (UTC) | Match Outcomes |
| Which heroes are popular, and which win? | Pick rate (hero appearances ÷ matches), win rate (wins ÷ appearances, heroes with 50+ games) | Overview, Match Outcomes |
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

**What the data is.** A sample of about 3,800 public matches (10 player rows per match) collected from the OpenDota API between Nov 20 and Dec 9, 2026. The window is short because the project runs on a Snowflake trial account.

**How to read it.** All figures describe this sample, not the full Dota 2 player base. The project demonstrates the pipeline, the dimensional model, the measures and the data quality checks, not conclusions about the game.

**Collection timing.** The API returns recent matches at the time of each run, so which matches are captured depends on when ingestion runs. Time-of-day and day-of-week patterns reflect collection times as well as play times.

**Known limitations.**
- About 12% of matches have no hero data (the source sends hero ID 0 for all 10 slots). They map to the Unknown hero (`-1`) in `dim_hero` and are excluded from hero metrics.
- Players with private profiles have no `account_id`. They are kept in match and hero stats but excluded from player metrics (DAU, WAU, retention, streaks).
- Matches with zero duration are kept and flagged (`is_zero_duration`), and excluded from duration and per-minute metrics (GPM, XPM, KDA).
- Hero win rates are noisy for heroes with few appearances, so hero win-rate visuals only include heroes with 50+ appearances.
- Data gap: the pipeline did not run Dec 3–8, 2026, so daily trends drop to near zero on those days, and last-7-day metrics (such as stickiness) are skewed when the selected range includes them.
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
| Project variables | `incomplete_day_threshold` in `dbt_project.yml`, read with `var()` in `dq_daily_match_volume` |
| Packages | `dbt_utils`: `generate_surrogate_key` for every surrogate key, `date_spine` for `dim_dates`, plus its generic tests |
| Generic tests | Each model's own `.yml`: `not_null`, `unique`, `relationships`, `accepted_values`, and from `dbt_utils`: `accepted_range`, `expression_is_true`, `unique_combination_of_columns`, `not_null_proportion`; some scoped with `where` (e.g. to skip Unknown rows or non-current snapshot versions) |
| Singular tests | `tests/singular/assert_ten_players_per_match.sql` |
| Documentation | Model and column descriptions in each model's `.yml` |
| dbt Fusion static analysis | `+static_analysis: strict` in `dbt_project.yml` |

## 🧭 Design Decisions and Trade-offs

The main choices I made in this project, why I made them, and what they cost.

| # | Decision | Why | Trade-off |
|---|---|---|---|
| 1 | The raw layer keeps data exactly as it comes from the API. No filtering, cleaning or removing duplicates when loading. All of that happens in dbt. | Raw data is the record of what the API sent. If I drop something while loading, it's gone for good. Logic in dbt can be changed and run again. | Raw has duplicates and keeps growing, so every model that reads it has to deal with duplicates. |
| 2 | Public matches are a sample, not every match. Each run starts a little behind the newest match ID and goes backward. It stops after a set number of pages, or when it reaches matches already loaded. | Starting from the newest IDs gave too many short matches, because longer games weren't finished yet. Starting a little behind fixes this. The page limit matches how many match details the loader can get per run, so the list of waiting matches doesn't grow. | It's a sample, so most players show up in only one or two matches. If a run fails after the first page, the next run skips the second page's matches, and they never get loaded. |
| 3 | Running the pipeline again gives the same final tables. Raw can get the same match twice (for example, after a failed run), but dbt removes the duplicates. It keeps one row per match ID, the newest load. Both fact tables update rows by keys that come from the API: `match_id` in `fct_match`, and `match_id` + `player_slot` in `fct_match_player`. `unique` tests check these keys on every build. | Running again after a failure gives the same result. The keys come from the API, not from the load, so a match loaded again replaces its old rows instead of adding new ones. | • Duplicates are removed in `fct_match`, not in staging, so other models that read `stg_matches` still see them. In a bigger project I'd remove them in staging.<br>• If two copies of a match have the same load ID, the model can pick either one. Adding `_dlt_id` as a second sort fixes it.<br>• The control table uses `_dlt_id`, not `match_id`. So when the same match is picked again, its details are fetched again, which uses extra API calls.<br>• Heroes and the constants tables (game modes, lobby types, regions, items) are emptied and then reloaded. If a load fails or another job reads the table at the same time, it can be empty for a moment. dlt's `insert-from-staging` option fixes this. |
| 4 | `dim_player` has an "unknown" row (`player_id = '-1'`, `account_id` null, `is_anonymous = true`) for players with private profiles. It's added with `UNION ALL` in `dim_player.sql`, the same way as the unknown rows in every other dimension. | OpenDota doesn't give `account_id` for private profiles. The unknown row keeps every fact row linked to a player, so no data is lost. Using the same pattern everywhere keeps the dimensions consistent. | All private players become one "player", so they're left out of player counts and their stats can't be told apart. |
| 5 | A hero can have several roles, so roles are in `dim_role`, linked by a `bridge_hero_role` table (one row per hero and role). | A hero like Anti-Mage is a Carry, Escape and Nuker at the same time. A bridge table is the normal way to model this without forcing one role per hero. | Role totals add up to more than the overall total, because one hero counts under each of its roles. It also needs care in Power BI. |
| 6 | `dim_hero` keeps history (SCD Type 2). Other dimensions just replace old values. | Heroes change almost every patch. Keeping history records each version of a hero and when it was active. | History starts from the first snapshot, and a change is caught only when the pipeline runs. Fact tables currently link to the hero's current version, not the version at match time, so a match shows the hero as it is today. Linking on match date would fix this. |
| 7 | Hero history is built with a dbt snapshot on top of an ephemeral staging model, using the `check` strategy instead of `timestamp`. | The staging step only feeds the snapshot, so it doesn't need its own table. Hero data is fully reloaded every run, so every row gets a new timestamp even when nothing changed. `check` compares the actual values and only saves a new version when something really changed. | `check` compares values on every run, which costs a little more than comparing timestamps. An ephemeral model can't be queried on its own when debugging. |
| 8 | Some tests repeat across layers. For example, hero ID is tested for uniqueness in staging, in the snapshot and in `dim_hero`. | This is a learning project. I kept the extra tests on purpose, to see where a snapshot can break and catch it at each layer. | More compute and longer builds. In a real project you'd usually test each rule once, where it can first break. |
| 9 | Child fact tables have their own dimension keys (`region_id`, `lobby_type_id`, `game_mode_id`, `match_date`) instead of linking through `fct_match`. `match_id` stays on the facts as a plain column, with no `dim_match`. | Power BI can't have two active paths between the same tables, so each fact links directly to the dimensions it needs. Match-level numbers like duration and kills aren't copied to player rows, because adding them up over 10 players would count them 10 times. | The same keys are repeated across facts. That takes little space, but they must stay consistent, so relationship tests check them. |
| 10 | Tower and barracks status is decoded in dbt. The raw bitmask numbers become clear true/false columns (like `top_tier_1`), using Snowflake's `GETBIT`. | DAX can't decode bits easily or quickly. Doing it once in SQL is cheaper, and report users see clear column names instead of numbers. | The bit positions are fixed in the code. If the game changes them, the model has to change too. |
| 11 | Zero-duration matches are kept and flagged (`is_zero_duration`), not deleted. | They still count as matches, but they break per-minute numbers, so they're tracked as a data quality issue. | Every duration-based measure (duration, GPM, XPM, KDA) has to leave them out. If one forgets, the averages are wrong. |
| 12 | The dashboard uses WAU instead of MAU. Stickiness is the latest day's DAU divided by WAU over the last 7 days. WAU stays blank until there are 7 full days of data. | The data covers about three weeks, so a 30-day MAU would never have a full month. Using metrics the data can support keeps the numbers honest. | DAU/WAU can't be compared directly with the usual DAU/MAU numbers other companies report. |


## 🚧 Status

- **Done:** ingestion (Python + dlt), dimensional model in dbt, Power BI dashboard
- **In progress:** pipeline reliability (safe re-runs, failure handling), data quality checks and page, dbt docs
- **Planned:** CI with GitHub Actions, dbt unit tests, Airflow orchestration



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
Open the `.pbix` file in Power BI Desktop and refresh it, or use the [live report](https://app.fabric.microsoft.com/view?r=eyJrIjoiNWM3YTk0OTItZmIwNC00YTY3LTk3NDctZTQzZDUxNWFhYjI4IiwidCI6IjM2Zjk5MzhhLTBiZjQtNGQ4OC1hNTYwLTJiMDdiYThmMGMzNCJ9&pageName=f93a031bd6a88a294261).
