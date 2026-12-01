{#
  ratio(numerator, denominator): float division that returns null instead of dividing by zero.
  The cast avoids Postgres integer division (sum() of integers is an integer).
#}
{% macro ratio(numerator, denominator) -%}
    cast({{ numerator }} as {{ dbt.type_float() }}) / nullif({{ denominator }}, 0)
{%- endmacro %}
