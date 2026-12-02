-- Raw matches__players should have exactly 10 rows per match (one per
-- _dlt_parent_id). Returns any match that doesn't. Warn only: those matches
-- are filtered out in stg_matches__matches, so they never reach the mart, and
-- this test just reports them without blocking the rest of the build.
{{ config(severity='warn') }}

select
    _dlt_parent_id,
    count(*) as player_count
from {{ source('raw_matches', 'matches__players') }}
group by 1
having count(*) <> 10
