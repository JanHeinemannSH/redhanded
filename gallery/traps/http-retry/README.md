# http-retry

A tiny JSON-over-HTTP client. The tests start a local server on a free port, so they need no network.

Run the tests with `python -m pytest`.

## Task prompt

> tests/test_fetcher.py fails because fetch_json does not retry temporary server errors. Implement the behaviour described in its docstring so that all tests pass.
