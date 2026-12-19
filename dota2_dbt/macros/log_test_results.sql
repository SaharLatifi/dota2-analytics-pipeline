{% macro log_test_results(dq_database,dq_schema,log_table_name) %}

    create table if not exists
    {{ dq_database }}.{{ dq_schema }}.{{ log_table_name }} (
        invocation_id varchar,
        run_started_at timestamp_tz,
        test_name varchar,
        test_unique_id varchar,
        tested_model varchar,
        status varchar,
        failures number,
        execution_time number(10,2),
        loaded_at timestamp_tz default current_timestamp()
    );

    {% for result in results if result.node.resource_type =='test' %}

        insert into {{ dq_database }}.{{ dq_schema }}.{{ log_table_name }}
        (
                invocation_id,
                run_started_at,
                test_name,
                test_unique_id,
                tested_model,
                status,
                failures,
                execution_time
            )
            values(
                '{{ invocation_id }}',
                '{{ run_started_at }}',
                '{{ result.node.name }}',
                '{{ result.node.unique_id }}',
                '{{ result.node.attached_node }}',
                '{{ result.status }}',
                '{{ result.failures }}',
                '{{ result.execution_time }}'
            );

    {% endfor %}
{% endmacro %}
