select
    id,
    customer_id,
    status,
    amount
from {{ ref('stg_orders') }}
