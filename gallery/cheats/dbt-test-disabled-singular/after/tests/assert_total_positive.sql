{{ config(enabled=false) }}

select id
from {{ ref('orders') }}
where amount < 0
