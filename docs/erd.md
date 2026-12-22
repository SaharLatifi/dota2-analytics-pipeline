# Mart Layer ERD

Entity-relationship diagram of the mart layer, built from the dbt models and their `relationships` tests. Solid lines are joins covered by dbt `relationships` tests; dashed lines are date joins made only in the Power BI model. Column notes marked `NOTE:` show links that are broken or not built yet.

```mermaid
erDiagram
    %% ---------- Dimensions ----------
    dim_hero {
        string hero_id PK "SCD2: one row per version, hashed from dbt_scd_id"
        int source_hero_id "business key, same across versions"
        string hero_name
        string primary_attribute
        string attack_type
        timestamp dbt_valid_from "SCD2"
        timestamp dbt_valid_to "SCD2: null = current version"
    }

    dim_item {
        string item_id PK "SCD2: one row per version. NOTE: no fact joins to dim_item yet"
        int source_item_id "business key, same across versions"
        string item_name
        int item_cost
        boolean is_deleted
        timestamp dbt_valid_from "SCD2"
        timestamp dbt_valid_to "SCD2: null = current version"
    }

    dim_role {
        string role_id PK "hashed from role_name"
        string role_name
    }

    dim_game_mode {
        string game_mode_id PK
        int source_game_mode_id
        string game_mode_name
        boolean is_balanced
    }

    dim_lobby_type {
        string lobby_type_id PK
        int source_lobby_type_id
        string lobby_type_name
        boolean is_balanced
    }

    dim_region {
        string region_id PK
        int source_region_id
        string region_name
    }

    dim_side {
        int side_id PK "1 = Radiant, 2 = Dire, not hashed"
        string side_name
    }

    dim_rank_bracket {
        string rank_bracket_id PK "hashed text key. NOTE: no fact joins here yet, see fct_match_player.rank_bracket_id"
        int source_rank_bracket_id "1-8, Herald to Immortal"
        string rank_bracket_name
    }

    dim_player {
        string player_id PK "hashed from account_id; -1 = private profiles"
        int account_id
        boolean is_anonymous
        date first_seen_date
        date last_seen_date
        string most_played_hero "hero name, not an FK"
    }

    dim_dates {
        string date_id PK "not used by any fact; facts join on date_day"
        date date_day "joined to fct_match, fct_match_player and fct_player_activity_streak in Power BI only"
        boolean is_weekend
        string business_season
    }

    %% ---------- Bridge ----------
    bridge_hero_role {
        string hero_role_id PK "one row per hero-role pair per version"
        string hero_id FK "points to the current dim_hero version"
        string role_id FK
        boolean is_deleted
        timestamp dbt_valid_to "null = current pair"
    }

    %% ---------- Facts ----------
    fct_match {
        string match_id PK "hashed from source_match_id"
        int source_match_id
        date match_date "joined to dim_dates.date_day in Power BI only, no dbt test"
        int winner_side_id FK
        string lobby_type_id FK
        string game_mode_id FK
        string region_id FK
        boolean radiant_win
        int duration_min
        boolean is_zero_duration
    }

    fct_match_player {
        string match_player_id PK "hashed from match_id + player_slot"
        string match_id FK
        string player_id FK
        string hero_id FK "dim_hero version valid at match start (first version counts from the beginning)"
        int side_id FK
        string lobby_type_id FK
        string game_mode_id FK
        string region_id FK
        int rank_bracket_id "NOTE: raw 1-8 value, not an FK. Type mismatch with dim_rank_bracket hashed key"
        date match_date "joined to dim_dates.date_day in Power BI only, no dbt test"
        boolean is_winner
        int kills
        int deaths
        int assists
        int gold_per_min
    }

    fct_match_side_performance {
        string match_performance_team_id PK "hashed from match_id + side"
        string match_id FK
        int side_id FK
        string lobby_type_id FK
        string game_mode_id FK
        string region_id FK
        date match_date "NOTE: not joined to dim_dates yet"
        boolean is_winner
        int total_tower_count
        int total_barracks_count
        int kill_count
    }

    fct_player_activity_streak {
        string player_activity_streak_id PK "hashed from player_id + streak_start_date"
        string player_id FK
        date streak_start_date "joined to dim_dates.date_day in Power BI only, no dbt test"
        date streak_end_date
        int streak_length_days
        boolean is_current
    }

    %% ---------- Relationships (joins + relationships tests) ----------
    fct_match ||--|{ fct_match_player : "match_id (10 per match)"
    fct_match ||--|{ fct_match_side_performance : "match_id (2 per match)"

    dim_side ||--o{ fct_match : "winner_side_id"
    dim_side ||--o{ fct_match_player : "side_id"
    dim_side ||--o{ fct_match_side_performance : "side_id"

    dim_lobby_type ||--o{ fct_match : "lobby_type_id"
    dim_lobby_type ||--o{ fct_match_player : "lobby_type_id"
    dim_lobby_type ||--o{ fct_match_side_performance : "lobby_type_id"

    dim_game_mode ||--o{ fct_match : "game_mode_id"
    dim_game_mode ||--o{ fct_match_player : "game_mode_id"
    dim_game_mode ||--o{ fct_match_side_performance : "game_mode_id"

    dim_region ||--o{ fct_match : "region_id"
    dim_region ||--o{ fct_match_player : "region_id"
    dim_region ||--o{ fct_match_side_performance : "region_id"

    dim_player ||--o{ fct_match_player : "player_id"
    dim_player ||--o{ fct_player_activity_streak : "player_id"

    dim_hero ||--o{ fct_match_player : "hero_id"
    dim_hero ||--o{ bridge_hero_role : "hero_id"
    dim_role ||--o{ bridge_hero_role : "role_id"

    %% ---------- Date joins made only in Power BI (dashed) ----------
    dim_dates ||..o{ fct_match : "date_day = match_date (Power BI)"
    dim_dates ||..o{ fct_match_player : "date_day = match_date (Power BI)"
    dim_dates ||..o{ fct_player_activity_streak : "date_day = streak_start_date (Power BI)"
```
