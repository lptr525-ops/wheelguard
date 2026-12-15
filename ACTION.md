# WheelGuard composite action

Run this step after building a trusted wheel and putting Python 3.10+ on `PATH` as `python`. The runner needs Bash. This illustrative workflow pins the pre-0.2 Action, whose reports lack the new identity fields.

```yaml
- name: Check wheel imports
  id: smoke
  uses: lptr525-ops/wheelguard@1bf4beaf28b47dee351cd1d934f408b07d6f500d
  with:
    wheel: 'dist/**/*.whl'
    imports: |
      example
      example.io
    cases: |
      baseline=
      pinned=numpy==2.0.0
    no-index: 'true'
    find-links: |
      wheelhouse
      shared wheels
    timeout: '180'
    report: results/smoke.json
- name: Show results even after a failure
  if: ${{ always() && steps.smoke.outputs.report != '' }}
  shell: bash
  env:
    REPORT: ${{ steps.smoke.outputs.report }}
    FAILED: ${{ steps.smoke.outputs.failed }}
  run: printf '%s failed. See %s\n' "$FAILED" "$REPORT"
```

## Inputs

Paths are relative to the job workspace unless absolute. Supply paths as written, without shell quoting inside a multiline value. Blank list lines are ignored.

| Input | Meaning | Default |
| --- | --- | --- |
| `wheel` | One existing `.whl` file or a glob with exactly one match. A literal file takes precedence. | Required |
| `imports` | One dotted Python module per line, in import order. | Required |
| `cases` | One unique `label=requirement` per line. Leave the requirement empty to test the wheel's own dependencies. | `baseline=` |
| `pythons` | One installed interpreter name or executable path per line. Each runs every case. | Current Python |
| `no-index` | `true` or `false`, case insensitive. | `false` |
| `find-links` | One existing local package directory per line. | None |
| `timeout` | Positive finite seconds per subprocess, not per job. | `120` |
| `report` | Single-line JSON destination. The action creates parent directories and rejects symlinks and wheel destinations. | `wheelguard.json` |

For offline runs, include all dependencies for every case and interpreter in the local directories. `find-links` alone still allows package indexes. `no-index` disables indexes but doesn't block direct URLs or network calls from package code. Use only trusted wheels and interpreters. A virtual environment isn't a sandbox.

## Results

`status` is `pass` or `fail` for a completed check and `error` when the action can't publish a usable report. `exit-code` records the numeric exit status. A nonzero CLI exit still fails the step. The action also fails if a successful process leaves a missing or invalid report or any failed row.

`total`, `passed` and `failed` count interpreter/case pairs, not modules. The job summary shows counts without package details. `report` gives the absolute path to the JSON file, including on test failure. The action doesn't upload it.

On error, counts and `report` are empty. A previous file may still exist, so use the output rather than a hard-coded path in later steps. Each run stages its report next to the destination and replaces the old file only after checking the new results.

## Offline regression tests

Run `python -I -m unittest discover -v` from the checkout. For the Action alone, run `python3 -I test_action.py -v`. The tests execute the embedded Bash block with a recording CLI for controlled reports and the real CLI for validation and missing-interpreter failures. They don't install packages or require a GitHub runner.
