{#
  ga4_param(key, type): one value from a GA4 event's event_params, by key.

  type: 'string' | 'int' | 'number' (int, float or double slot, as a float).
  The warehouse-specific SQL for GA4 lives only here and only staging calls it (plan 3a):
    - postgres: event_params is the BigQuery array kept as jsonb by tools/digital/extract_ga4.py
    - bigquery: the native repeated record of a GA4 export
  Add a snowflake__ version to run on Snowflake.
#}
{% macro ga4_param(key, type='string') -%}
    {%- if not modules.re.match('^[a-z_][a-z0-9_]*$', key) -%}
        {{ exceptions.raise_compiler_error("ga4_param: invalid key " ~ key) }}
    {%- endif -%}
    {%- if type not in ('string', 'int', 'number') -%}
        {{ exceptions.raise_compiler_error("ga4_param: type must be string, int or number, got " ~ type) }}
    {%- endif -%}
    {{ return(adapter.dispatch('ga4_param')(key, type)) }}
{%- endmacro %}

{% macro postgres__ga4_param(key, type) -%}
    {%- set path = "'$[*] ? (@.key == \"" ~ key ~ "\").value" -%}
    {%- if type == 'string' -%}
        (jsonb_path_query_first(event_params, {{ path }}.string_value') #>> '{}')
    {%- elif type == 'int' -%}
        cast(jsonb_path_query_first(event_params, {{ path }}.int_value') #>> '{}' as bigint)
    {%- else -%}
        cast(coalesce(
            jsonb_path_query_first(event_params, {{ path }}.int_value') #>> '{}',
            jsonb_path_query_first(event_params, {{ path }}.double_value') #>> '{}',
            jsonb_path_query_first(event_params, {{ path }}.float_value') #>> '{}'
        ) as double precision)
    {%- endif -%}
{%- endmacro %}

{% macro bigquery__ga4_param(key, type) -%}
    {%- if type == 'string' -%}
        (select value.string_value from unnest(event_params) where key = '{{ key }}')
    {%- elif type == 'int' -%}
        (select value.int_value from unnest(event_params) where key = '{{ key }}')
    {%- else -%}
        (select coalesce(cast(value.int_value as float64), value.double_value, value.float_value)
         from unnest(event_params) where key = '{{ key }}')
    {%- endif -%}
{%- endmacro %}
