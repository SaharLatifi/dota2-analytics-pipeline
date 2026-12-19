
{{ config(materialized='view') }}

select 
    invocation_id,
    run_started_at,
    test_name,
    test_unique_id,
    case
    when nullif(nullif(tested_model, ''), 'None') is not null
        then split_part(tested_model, '.', 3)
    when test_name like '%source_%'
        then 'raw sources'
    else 'singular tests'
end as tested_model,
    status,
    failures,
    execution_time

from {{ source('dbt_metadata', 'dq_test_results') }}
qualify invocation_id = first_value(invocation_id)
    over (order by run_started_at desc)