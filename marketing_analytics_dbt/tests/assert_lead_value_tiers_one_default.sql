{# Exactly one tier prices leads that arrive without a value (int_ga4__sessions). #}
select count(*) as default_tiers
from {{ ref('lead_value_tiers') }}
where is_default
having count(*) <> 1
