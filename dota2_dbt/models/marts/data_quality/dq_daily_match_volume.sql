with match_date_range as
(
        -- Limit the date range to the available match dates in the fct_match table. This ensures that days before the first match
        -- and future days are not flagged as "no matches".
        select min(match_date) as min_match_date, max(match_date) as max_match_date
        from {{ ref('fct_match') }}
) , daily_match_count as
(
        select d.date_day as match_date, count(f.match_id) as match_count
        from {{ ref('dim_dates') }} d
        cross join match_date_range r
        left join {{ ref('fct_match') }} f on d.date_day = f.match_date
        where d.date_day between r.min_match_date and r.max_match_date
        group by d.date_day
) , median_match_count as
(
        select percentile_cont(0.5) within group (order by match_count) as median_match_count
        from daily_match_count
        where match_count > 0
)

select
    d.match_date ,
    d.match_count,
    m.median_match_count,
    m.median_match_count * {{ var('incomplete_day_threshold') }} as threshold_match_count,
    d.match_count / m.median_match_count as match_count_ratio,
    case
        when d.match_count = 0 then 1 -- "no_matches_day"
        when d.match_count < ( m.median_match_count * {{ var('incomplete_day_threshold') }} ) then 2      -- "incomplete_day"
        else 0
    end as match_quality_flag
from daily_match_count d
cross join median_match_count m
