{% macro dq_completeness(schema_name, source_table, col_name, expected_to_be_missing,missing_value) %}

{% set query %}
    select 
        '{{ col_name }}' as col_name ,
        '{{ source_table }}' as source_table,
        count(*) as total_rows,
        {% if missing_value == 'zero' %}
            count( nullif({{col_name}}, 0) ) as total_populated,
            count(*) - count( nullif({{col_name}} ,0)) as total_missing,
            1.0 * count(nullif( {{col_name}} ,0) ) / nullif(count(*) ,0 ) as pct_populated,
        {% else %}
            count( {{col_name}} ) as total_populated,
            count(*) - count( {{col_name}} ) as total_missing,
            1.0 * count( {{col_name}} ) / nullif(count(*) ,0 ) as pct_populated,
        {% endif %}
        {{ expected_to_be_missing }} as missing_expected
    from {{ source(schema_name, source_table) }}
{% endset %}

{# {{ log(query , info=True) }} #}

{{ return(query) }}
{% endmacro %}
