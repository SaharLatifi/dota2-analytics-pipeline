{% macro dq_duplicate_summary(model_name, key_columns, order_column='dlt_load_id') %}
{%- set keys = key_columns | join(', ') -%}

-- Subquery instead of a CTE, so several calls can be combined with union all
select
    '{{ model_name }}' as source_table,
    '{{ keys }}' as key_columns,
    count(*) as raw_rows,
    count(distinct {{ keys }}) as distinct_keys,
    count_if(row_num > 1) as duplicate_rows,
    count_if(row_num = 2) as keys_with_duplicates
from (
    select
        {{ keys }},
        row_number() over (
            partition by {{ keys }}
            order by {{ order_column }} desc
        ) as row_num
    from {{ ref(model_name) }}
) ranked

{% endmacro %}
