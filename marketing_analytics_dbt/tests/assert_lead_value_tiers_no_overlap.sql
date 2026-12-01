{# Two tiers overlap when each starts before the other ends ([min_value, max_value) ranges). #}
select
    a.deal_size_tier as tier_a,
    b.deal_size_tier as tier_b
from {{ ref('lead_value_tiers') }} as a
inner join {{ ref('lead_value_tiers') }} as b
    on a.tier_order < b.tier_order
    and a.min_value < b.max_value
    and b.min_value < a.max_value
