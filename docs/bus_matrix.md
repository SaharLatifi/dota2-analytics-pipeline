# Enterprise Bus Matrix

Which business process (fact) uses which dimension, and at what grain.
Companion to the [ERD](./erd.md) and the source-to-target mappings
([raw → staging](./sttm_raw_to_staging.xlsx),
[staging → mart](./sttm_staging_to_mart.xlsx)).

## Matrix

| Business process (fact) | Grain | Date | Game Mode | Lobby Type | Region | Side | Player | Hero | Role | Rank Bracket | Item |
|---|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **fct_match** | One row per match | ◐ | ● | ● | ● | ● | — | — | — | — | — |
| **fct_match_player** | One row per player per match (10 per match) | ◐ | ● | ● | ● | ● | ● | ● | ↳ | ○ | — |
| **fct_match_side_performance** | One row per side per match (2 per match) | ○ | ● | ● | ● | ● | — | — | — | — | — |
| **fct_player_activity_streak** | One row per streak of consecutive play days per player | ◐ | — | — | — | — | ● | — | — | — | — |

**Legend:**
● foreign key on the fact, checked by a dbt `relationships` test and related in Power BI
&nbsp;·&nbsp; ◐ date link in Power BI only (`dim_dates.date_day`), no dbt test
&nbsp;·&nbsp; ○ the column is on the fact but not linked to the dimension yet
&nbsp;·&nbsp; ↳ reachable only through `bridge_hero_role` (many-to-many)
&nbsp;·&nbsp; — not applicable at this grain

Notes on specific cells:

- **fct_match → Side** is `winner_side_id`. On the other facts it's the side the row belongs to (`side_id`).
- **Date** joins on `match_date` for `fct_match` and `fct_match_player`, and on `streak_start_date` for `fct_player_activity_streak`. `fct_match_side_performance` carries `match_date` but has no relationship to `dim_dates`.
- **fct_match_player → Hero** is point-in-time: `hero_id` is the `dim_hero` version that was valid when the match started. Each hero's first version counts from the beginning, so matches played before the first snapshot run still resolve to a real hero.
- **fct_match_player → Rank Bracket** is still the raw `source_rank_bracket_id` (1–8), not the hashed `dim_rank_bracket.rank_bracket_id`, so it can't be used as a foreign key yet.
- **Item:** `dim_item` is built (SCD Type 2) but no fact uses it yet. Match-level item purchases aren't loaded.
- Every foreign key falls back to the dimension's `'-1'` Unknown row instead of dropping the fact row. The exceptions are `side_id` and `winner_side_id`, which are derived and never unknown.

## Why match-level keys are repeated on every fact

`region_id`, `lobby_type_id`, `game_mode_id` and `match_date` belong to the
match, but they are copied from `fct_match` onto `fct_match_player` and
`fct_match_side_performance`. That way each fact relates to the conformed
dimensions directly. Without the copies, filtering player stats by region
would go dimension → `fct_match` → `fct_match_player`. That is a
fact-to-fact path, which a Power BI model shouldn't rely on. The cost is a few
repeated columns per row, which is small at this data volume.

`match_id` is still on both child facts (tested against `fct_match`) for
drill-across to match-level attributes that weren't copied, such as
`duration_bucket` or the kill counts.

## Fan-out warning: Hero → Role

`dim_role` is reachable from `fct_match_player` through `hero_id` →
`bridge_hero_role` → `dim_role`, and that bridge is **one-to-many**: a hero
can have several roles at once (e.g. Carry, Escape and Nuker). Joining
`fct_match_player` to `dim_role` through the bridge turns one player-match
row into one row per role. That is correct for questions like "performance
of heroes classified as Carry". But don't join the two when a query also
needs an accurate row count or sum at the player-match grain. Aggregate by
role in its own query instead.

The bridge only links each hero's **current** version. Because
`fct_match_player.hero_id` is point-in-time, a match played on an older hero
version isn't reached through the bridge when filtering by role.

## Grain reference

| Table | Grain | One row represents | Build |
|---|---|---|---|
| `fct_match` | Match | One played match. Raw `matches` is append-only and can hold the same match more than once; this fact keeps the latest load per `source_match_id` | Incremental (merge) |
| `fct_match_player` | Player × Match | One player's performance in one match | Incremental (merge) |
| `fct_match_side_performance` | Side × Match | One side's towers, barracks and kills in one match (Radiant and Dire rows unpivoted from `fct_match`) | Incremental (merge) |
| `fct_player_activity_streak` | Player × Streak | One run of consecutive days a player played; `is_current` if it reaches the latest match date in the data | Full rebuild |
| `dim_game_mode`, `dim_lobby_type`, `dim_region` | One row per business entity | Lookup from the OpenDota constants, SCD Type 1 | Table |
| `dim_side` | One row per side | Radiant (1) or Dire (2), from a seed. `side_id` is kept un-hashed so facts can derive it | Table |
| `dim_rank_bracket` | One row per rank bracket | Herald … Immortal, from a seed | Table |
| `dim_player` | One row per known player | A player with a public `account_id`, with first/last seen dates and most-played hero; private profiles share the Unknown row | Table |
| `dim_dates` | One calendar day | Generated date spine, 2026-01-01 to 2027-12-31 | Table |
| `dim_role` | One row per role | Distinct role names from the hero-role snapshot | Table |
| `dim_hero` | Hero × Version | One version of a hero (SCD Type 2) | Table, from snapshot |
| `dim_item` | Item × Version | One version of an item (SCD Type 2) | Table, from snapshot |
| `bridge_hero_role` | Hero × Role × Version | One hero-role assignment (many-to-many resolved), with `is_deleted` when a hero loses a role | Table, from snapshot |

## SCD Type 2: `dim_hero`, `dim_item` and `bridge_hero_role`

Every other dimension is SCD Type 1: rebuilt in place, no history. Heroes,
items and hero roles are the exception, because they change in the game
itself: heroes get reworked and items get rebalanced almost every patch.

| Table | Built from snapshot | Tracked columns (`check_cols`) | Deletes |
|---|---|---|---|
| `dim_hero` | `scd_master_data_heroes` | `hero_name`, `primary_attribute`, `attack_type`, `leg_count` | Not tracked |
| `dim_item` | `scd_master_data_items` | `item_name`, `item_cost` | `hard_deletes: new_record` (`is_deleted`) |
| `bridge_hero_role` | `scd_master_data_heroes__roles` | `role_name` | `hard_deletes: new_record` (`is_deleted`) |

Which version a fact uses:

- `fct_match_player.hero_id` → the hero version valid when the match started (point-in-time).
- `dim_player.most_played_hero` and `bridge_hero_role.hero_id` → the current hero version, on purpose.

### How the history is built

`stg_master_data__heroes`, `stg_master_data__heroes_roles` and
`stg_master_data__items` are `ephemeral`. They get no table or view in
Snowflake and are inlined as CTEs into the three snapshots, which hold the
history.

Two things differ from how the SCD Type 1 dimensions are built:

- **The snapshot key must stay the same across runs.** The master-data
  tables are reloaded with `disposition="replace"`, so `_dlt_id` changes on
  every sync and can't identify "the same hero". The hero and item snapshots
  use the OpenDota id (`source_hero_id`, `source_item_id`) as `unique_key`.
  The role snapshot uses `staging_hero_role_id`, hashed from
  `(source_hero_id, role_name)`.
- **The snapshots use `strategy: check`, not `timestamp`.** The load
  timestamp changes on every sync whether or not the data changed, so
  `timestamp` would create a new version of every row on every run. `check`
  only versions a row when one of the tracked columns actually changes.

One wrinkle for hero roles: the role's `unique_key` is built from
`role_name`, so `check_cols` can never see "the same role changed". A
changed name is a new key. The real history event is a hero gaining or
losing a role, which shows up as a new key appearing or an old one
disappearing. `hard_deletes: new_record` records a lost role as its own
row instead of letting it vanish.
