# Gate CI on a WheelGuard report

Run the companion with Python 3.10 or later. It reads a UTF-8 JSON file or `-` for standard input. It does not install packages, import the reported modules or open paths named in the report.

```sh
python3 tools/wg_contracts.py report.json --require-plan \
  --require-import sample.api --require-case base --require-case old \
  --require-python 3.10 --require-python 3.12
```

Repeat any coverage flag to require every listed value. Additional coverage is allowed. Import names and case labels match exactly. Python `3.12` matches the observed major and minor, while `3.12.1` requires that exact release. The interpreter command and host Python do not count. Check the producer’s exit status separately and use a fresh report path for each job. A consistent report cannot prove its origin or freshness.

## Exit status

- `0`: Every result passed and the report meets the requested coverage.
- `1`: A completed case failed or the report lacks requested coverage. Diagnostics go to standard error without the subprocess logs.
- `2`: Invalid arguments, unreadable input, malformed evidence, an interruption or an incomplete matrix. Treat both nonzero codes as CI failures.

## What counts as complete?

For schema version 1, each interpreter in `run.interpreters` must have exactly one row for each label in `run.cases`. Row order does not matter. The gate recomputes summary counts and failures by stage. It rejects an interrupted run even when every row is present. A report with any of `schema_version`, `run` or `summary` must supply all three.

Legacy reports contain `wheel`, `imports` and `results` but no plan. The gate checks the full matrix implied by the rows. It cannot detect an entirely omitted interpreter or case from those rows alone. Set coverage flags from your CI configuration or use `--require-plan` to reject legacy input.

A case must retain its requirement across interpreters. Each interpreter must report a consistent Python version. Failures before inventory completes must have a null version and empty inventory. Later rows need a version and nonempty inventory with distinct distribution names after normalization. A passing row must reach `complete` and list the requested imports in its success message. When present, import receipts must agree with the module sequence. The gate does not verify distribution ownership or resolve dependency requirements.

Run `python3 -I -m unittest discover -s tests -t . -p test_contracts.py -v` offline. The integration test builds a temporary wheel and uses the local interpreter’s `venv` and `ensurepip` support.
