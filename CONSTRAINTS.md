# Compare WheelGuard inventories and export pip constraints

Run `tools/wg_constraints.py` from the checkout with Python 3.10 or later. It reads the UTF-8 JSON report from `wheelguard --json` without installing packages or running the recorded interpreters.

```sh
python3 tools/wg_constraints.py export report.json --case old --python python3.11 -o pins.txt
python3 tools/wg_constraints.py diff report.json --case old --other-case new --python python3.11
python3 tools/wg_constraints.py diff report.json --case old --against rerun.json --other-case old --json
python3 tools/wg_constraints.py conflicts report.json --python python3.11 --json
```

Use the exact `case` label and `python` executable string in `results`, not `python_version`. Omit `--python` when the label alone identifies one row. For `diff`, `--other-python` defaults to `--python`. Without `--against`, both rows come from the same report.

## Reading the output

`export` writes sorted `name==version` lines for every observed distribution, including the wheel and tools such as pip. It lowercases names and replaces runs of dots, underscores and hyphens with a hyphen. It keeps version spelling intact. With `--json`, it writes a name-to-version object.

Use `python3 -m pip install -c pins.txt ./dist/example-1.0-py3-none-any.whl` with your own trusted wheel. Constraints restrict versions only for packages pip would install. They don't request every package, verify hashes or record the platform. Keep the original wheelhouse and interpreter if you need to repeat a run.

`diff` marks additions with `+`, removals with `-` and changes with `~`. JSON has `added` and `removed` version maps and a `changed` map with `before` and `after` versions. Equivalent spellings such as `1` and `1.0` compare equal.

`conflicts` checks all rows unless you filter by interpreter. Its JSON maps each conflicting package to observations with `case`, `python` and `version`. A missing package imposes no constraint. A public pin like `==1` permits `1+cpu`, so `diff` reports that build change but `conflicts` does not. Pins for `1+cpu` and `1+gpu` conflict. This check does not resolve dependency requirements.

## Errors and exit status

A completed comparison returns 0 even when it finds differences. Input and output errors return 2 with a diagnostic on stderr. Use `-o FILE` to replace a file only after validation; shell redirection can truncate it before the command starts. Neither report can serve as the output file.

A failed import can still leave a usable `installed` inventory. An empty or missing inventory in a selected row stops the command. The tool rejects ambiguous selections, duplicate JSON keys, colliding distribution names and versions outside the supported concrete PEP 440 syntax (ASCII, at most 512 characters, no surrounding whitespace). It never substitutes the requested requirement for an observed version.

Run the offline tests with `python3 -m unittest -v tests.test_constraints`.
