{#
  replica_identity_full(): hook SQL for incremental models that DELETE rows (delete+insert).
  Postgres rejects DELETE on a table in a logical-replication publication unless it has a
  replica identity. Neon has no publication today (plan, risk 4), but the hook is harmless and
  keeps the model safe if one is added. Same pattern as models/marts/customer_analytic_layer.sql.

  Use: pre_hook=replica_identity_full(incremental_only=true), post_hook=replica_identity_full()
#}
{% macro replica_identity_full(incremental_only=false) -%}
    {%- if target.type == 'postgres' and (not incremental_only or is_incremental()) -%}
        alter table {{ this }} replica identity full
    {%- endif -%}
{%- endmacro %}
