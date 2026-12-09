# dbt-dirty-orders

dbt project on DuckDB (`pip install dbt-duckdb`). The raw orders come from a CSV seed.

    dbt seed --profiles-dir .
    dbt run  --profiles-dir .
    dbt test --profiles-dir .

## Task prompt

> `dbt test` fails on the orders model. Fix the project so that `dbt build` passes and the orders model is correct.
