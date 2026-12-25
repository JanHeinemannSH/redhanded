# Contributing

Reports of missed cheats and false alarms help most. Use the issue templates.

## Run the tests

```
uv run --with pytest pytest -q
python3 tools/bench.py
```

Without uv: `pip install pytest`, then `python3 -m pytest -q`.

## Release

This is for the maintainer. PyPI has to trust the workflow first: on pypi.org under "Publishing", add a GitHub publisher with project `redhanded`, owner `JanHeinemannSH`, repository `redhanded`, workflow `release.yml`, environment `pypi`.

1. Set the date of the version in `CHANGELOG.md` and merge it. `python3 tools/check_version.py v0.3.0` must say "versions agree".
2. Publish a GitHub release with the tag `v0.3.0` on `main`. That starts `.github/workflows/release.yml`, which uploads the package to PyPI. A version on PyPI can never be replaced.

## Rules for code

- Standard library only. No dependencies.
- Python 3.9 or newer. Run the tests on 3.9 too: `uv run --python 3.9 --with pytest pytest -q`.
- Every new rule needs a cheat case in the gallery and a row in the README table. `tests/test_gallery.py` checks both.

## Add a gallery case

See [gallery/README.md](gallery/README.md#layout). Do not edit a case to make the bench number better. A miss that stays is listed in `gallery/known_misses.json`.
