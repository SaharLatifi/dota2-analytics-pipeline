{{ config(
    materialized='incremental',
    unique_key='match_player_id',
    incremental_strategy='merge',
    on_schema_change='sync_all_columns',
    merge_exclude_columns = ['created_at']
) }}


with hero_versions as
(
    select
        hero_id,
        source_hero_id,
        dbt_valid_from,
        dbt_valid_to,
        -- the earliest version of each hero counts from the beginning, so matches
        -- played before the first snapshot run still resolve to a real hero
        row_number() over (partition by source_hero_id order by dbt_valid_from) = 1 as is_first_version
    from {{ ref('dim_hero') }}
    where source_hero_id is not null   -- skip the synthetic 'Unknown' row
)

, match_player as
(
    select
        m.match_id,
        mp.source_match_id,
        mp.staging_match_id,
        mp.staging_match_player_id  ,
        mp.account_id,
        rank_bracket_id ,
        rank_star ,
        player_slot,
        -- null, 0 (no hero picked) or unmapped source ids fall back to dim_hero's 'Unknown' member
        coalesce(h.hero_id, '-1') as hero_id,
        is_radiant,
        m.radiant_win,
        m.region_id,
        m.lobby_type_id,
        m.game_mode_id,
        m.match_date,
        m.patch,
        m.duration_min,
        m.is_zero_duration,
        kills,
        deaths,
        assists,
        kda,
        gold_per_min,
        xp_per_min,
        level,
        net_worth,
        last_hits,
        denies,
        hero_damage,
        tower_damage,
        teamfight_participation,
        towers_killed,
        roshans_killed,
        lane,
        lane_role,
        lane_efficiency,
        actions_per_min,
        mp.dlt_row_id,
        mp.dlt_load_id
    from {{ ref('stg_matches__match_players')}}   mp
        inner join  {{ ref('fct_match') }} m on m.staging_match_id = mp.staging_match_id
        -- point-in-time: the hero version that was valid when the match started
        left join hero_versions h
            on h.source_hero_id = mp.source_hero_id
            and (m.started_at >= h.dbt_valid_from or h.is_first_version)
            and (m.started_at <  h.dbt_valid_to   or h.dbt_valid_to is null)
        
    {% if is_incremental() %}
        where mp.dlt_load_id > (select coalesce(max(dlt_load_id),0) from {{ this }})
    {% endif %}
        
) , match_player_with_surrogate_key as (
    select 
        {{ dbt_utils.generate_surrogate_key(['match_id', 'mp.player_slot']) }} as match_player_id,
        match_id,
        staging_match_player_id ,
        coalesce(p.player_id, '-1') as player_id,
        rank_bracket_id ,
        rank_star ,
        player_slot,
        hero_id,
        case --radiant side id = 1, dire side id = 2
            when is_radiant = true then 1
            when is_radiant = false then 2
            else null
        end as side_id,
        is_radiant = radiant_win as is_winner,
        region_id,
        lobby_type_id,
        game_mode_id,
        match_date,
        patch,
        duration_min,
        is_zero_duration,
        kills,
        deaths,
        assists,
        kda,
        gold_per_min,
        xp_per_min,
        level,
        net_worth,
        last_hits,
        denies,
        hero_damage,
        tower_damage,
        teamfight_participation,
        towers_killed,
        roshans_killed,
        lane,
        lane_role,
        lane_efficiency,
        actions_per_min,
        mp.dlt_load_id,
        mp.dlt_row_id    ,
        current_timestamp() as created_at,
        current_timestamp() as updated_at    
    from match_player mp
        left join {{ ref('dim_player') }} p on mp.account_id = p.account_id
)

select *
from match_player_with_surrogate_key


