{%- set source = [
    {'model' : 'stg_matches__matches','key_columns' : ['source_match_id']} ,
    {'model' : 'stg_matches__match_players','key_columns' : ['source_match_id', 'player_slot']} ,
] -%}


{% for s in source %}
    {{ dq_duplicate_summary(s.model,s.key_columns) }}
    {% if not loop.last %} union all {% endif %}
{% endfor %}



/*with ranked as (

    select
        source_match_id,
        row_number() over (
            partition by source_match_id
            order by dlt_load_id desc
        ) as row_num
    from {{ ref('stg_matches__matches') }}

)

select
    'matches'                        as source_table,
    count(*)                         as raw_rows,
    count(distinct source_match_id)  as distinct_matches,
    count_if(row_num > 1)            as duplicate_rows,
    count_if(row_num = 2)            as matches_with_duplicates
from ranked*/