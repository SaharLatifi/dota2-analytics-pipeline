-- Using 'on_schema_change=sync_all_columns' to ensure that any schema changes in the source are automatically reflected in the incremental model during runs.
-- This helps prevent errors if columns are added or removed in the upstream sources.
{{ config(
    materialized='incremental',
    unique_key='match_id',
    incremental_strategy='merge',
    on_schema_change='sync_all_columns',
    merge_exclude_columns = ['created_at']
) }}


with source_matches as
(
    select 
        row_number() over(partition by source_match_id order by dlt_load_id desc) as row_num,,
        staging_match_id ,
        source_match_id,
        match_date,
        started_at,
        duration_min, 
        radiant_win,
        radiant_tower_status_bitmask,
        dire_tower_status_bitmask,
        radiant_barracks_status_bitmask,
        dire_barracks_status_bitmask,
        radiant_kill_count,
        dire_kill_count,
        first_blood_time_sec,
        human_players , 
        source_lobby_type_id,
        source_game_mode_id,
        source_region_id,
        patch, 
        parse_version,
        is_parsed,
        dlt_row_id, 
        dlt_load_id
    from {{ ref('stg_matches__matches')}}    
        
    {% if is_incremental() %}
        where dlt_load_id > (select coalesce(max(dlt_load_id),0) from {{ this }})
    {% endif %}

) , source_matches_dedup as (
    select *
    from source_matches
    where row_num = 1

) , match_enriched as (
    select 
        {{ dbt_utils.generate_surrogate_key(['source_match_id']) }} as match_id,
        staging_match_id ,
        source_match_id,
        match_date,
        started_at,
        duration_min,
        case 
            when duration_min < 5 then '<5'
            when duration_min >= 5 and duration_min < 10 then '5-10'
            when duration_min >= 10 and duration_min < 15 then '10-15'
            when duration_min >= 15 and duration_min < 20 then '15-20'
            when duration_min >= 20 then '20+'
            else null
        end as duration_bucket,
        case 
            when duration_min = 0 then true
            else false
        end as is_zero_duration,
        radiant_win, 
        case --radiant side id = 1, dire side id = 2
            when radiant_win = true then 1
            when radiant_win = false then 2
            else null
        end as winner_side_id,
        radiant_tower_status_bitmask,
        dire_tower_status_bitmask,
        radiant_barracks_status_bitmask,
        dire_barracks_status_bitmask,
        radiant_kill_count,
        dire_kill_count,
        first_blood_time_sec,
        human_players ,
        -- null or unmapped source ids fall back to the 'Unknown' member (-1) of each dimension
        coalesce(lt.lobby_type_id, '-1') as lobby_type_id,
        coalesce(gm.game_mode_id, '-1') as game_mode_id,
        coalesce(r.region_id, '-1') as region_id,
        patch,
        parse_version,
        is_parsed,
        dlt_row_id,
        dlt_load_id,
        current_timestamp() as created_at,
        current_timestamp() as updated_at
    from source_matches_dedup   m
        left join {{ ref('dim_lobby_type') }} lt on m.source_lobby_type_id = lt.source_lobby_type_id
        left join {{ ref('dim_game_mode') }} gm on m.source_game_mode_id = gm.source_game_mode_id
        left join {{ ref('dim_region') }} r on m.source_region_id = r.source_region_id
)

select    *
from match_enriched
-- match_date is a required attribute, not an FK with an Unknown fallback — a null
-- here is bad source data, so the row is dropped rather than loaded into the mart.
where match_date is not null 