select
    id,
    customer_id,
    status,
    amount
from {{ ref('raw_orders') }}
