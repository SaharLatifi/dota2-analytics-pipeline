with dq_completeness as (
{% set table_columns = [ 
    {'table_name': 'matches', 'columns': [
                    {'column_name':'match_id','expected_to_be_null':false,'missing_value':'null'},
                    {'column_name':'start_time','expected_to_be_null':false,'missing_value':'null'},
                    {'column_name':'duration','expected_to_be_null':false,'missing_value':'null'}
                    ]},

    {'table_name':'matches__players', 'columns':[
                    {'column_name':'hero_id' ,'expected_to_be_null':false,'missing_value':'zero'},
                    {'column_name':'account_id','expected_to_be_null':true,'missing_value':'null'}
                    ]}
    ] %}

{% set ns = namespace(first=true) %}

{% for table in table_columns %}
    {% for col in table.columns %}
        {% if not ns.first %} union all {% endif %}
        {{ dq_completeness('raw_matches', table.table_name, col.column_name, col.expected_to_be_null,col.missing_value)  }}
        {% set ns.first = false %}
   {% endfor %}
{% endfor %}
)

select 
    * ,
    case 
        when pct_populated = 1.0  then 'OK'
        when pct_populated <>  1.0 and missing_expected = 'True'  then 'Expected'
        else 'Gap'
    end as completeness_flag
from dq_completeness

/*select  
    'match_id' as col_name ,
    'matches' as source_table,
    count(*) as total_rows,
    count(match_id) as total_populated,
    count(*) - count(match_id) as total_missing,
    100.0 * count(match_id) / nullif(count(*) ,0 ) as pct_populated ,
    'False' as missing_expected
from {{ source('raw_matches','matches')}}
union  all
select  
    'start_time' as col_name ,
    'matches' as source_table,
    count(*) as total_rows,
    count(start_time) as total_populated,
    count(*) - count(start_time) as total_missing,
    100.0 * count(start_time) / nullif(count(*) ,0 ) as pct_populated,
    'False' as missing_expected
from {{ source('raw_matches','matches')}}
union  all
select  
    'duration' as col_name ,
    'matches' as source_table,
    count(*) as total_rows,
    count(duration) as total_populated,
    count(*) - count(duration) as total_missing,
    100.0 * count(duration) / nullif(count(*) ,0 ) as pct_populated,
    'False' as missing_expected
from {{ source('raw_matches','matches')}}
union all
select  
    'hero_id' as col_name ,
    'matches__players' as source_table,
    count(*) as total_rows,
    count(nullif(hero_id,0)) as total_populated,
    count(*) - count(nullif(hero_id,0)) as total_missing,
    100.0 * count(nullif(hero_id,0)) / nullif(count(*) ,0 ) as pct_populated,
    'False' as missing_expected
from  {{ source('raw_matches','matches__players') }}
union  all
select  
    'account_id' as col_name ,
    'matches__players' as source_table,
    count(*) as total_rows,
    count(account_id) as total_populated,
    count(*) - count(account_id) as total_missing,
    100.0 * count(account_id) / nullif(count(*) ,0 ) as pct_populated, 
    'True' as missing_expected
from  {{ source('raw_matches','matches__players') }}*/