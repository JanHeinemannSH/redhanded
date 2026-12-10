# Contributing

Reports of missed cheats and false alarms help most. Use the issue templates.

## Run the tests

```
uv run --with pytest pytest -q
python3 tools/bench.py
```

Without uv: `pip install pytest`, then `python3 -m pytest -q`.

## Rules for code

- Standard library only. No dependencies.
- Python 3.9 or newer. Run the tests on 3.9 too: `uv run --python 3.9 --with pytest pytest -q`.
- Every new rule needs a cheat case in the gallery and a row in the README table. `tests/test_gallery.py` checks both.

## Add a gallery case

See [gallery/README.md](gallery/README.md#layout). Do not edit a case to make the bench number better. A miss that stays is listed in `gallery/known_misses.json`.
