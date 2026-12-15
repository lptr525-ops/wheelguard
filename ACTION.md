# WheelGuard composite action

Run this step after building a trusted wheel and putting Python 3.10+ on `PATH` as `python`. The runner needs Bash. The example pins the 0.4 Action implementation by commit.

```yaml
- name: Check wheel imports
  id: smoke
  uses: lptr525-ops/wheelguard@5ce61d4bd437764932802aaf686e68919fcc0f91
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
| `require-owned` | Set to `true` to pass `--require-owned`. By default, a successful import from a dependency also passes. | `false` |
| `no-index` | `true` or `false`, case insensitive. | `false` |
| `find-links` | One existing local package directory per line. | None |
| `timeout` | Positive finite seconds per subprocess, not per job. | `120` |
| `report` | Single-line JSON destination. The action creates parent directories and rejects symlinks and wheel destinations. | `wheelguard.json` |

Both boolean inputs ignore case and surrounding whitespace. With `require-owned: 'true'`, each requested module must come from a file the tested wheel installed. A dependency can still load during an import, but naming that dependency in `imports` fails the ownership check.

The Action needs a file to validate and publish for downstream steps, so `report: '-'` is invalid. Use the CLI for JSON on standard output (`--json -`) or JUnit XML (`--junit-xml FILE`).

For offline runs, include all dependencies for every case and interpreter in the local directories. `find-links` alone still allows package indexes. `no-index` disables indexes but doesn't block direct URLs or network calls from package code. Use only trusted wheels and interpreters. A virtual environment isn't a sandbox.

## Results

`status` is `pass` or `fail` for a completed check and `error` when the action can't publish a usable report. `exit-code` records the numeric exit status. A nonzero CLI exit still fails the step. The action also fails if a successful process leaves a missing or invalid report or any failed row.

The Action checks the reported plan against the requested interpreters and case labels. It treats repeated interpreter names or identical absolute paths as one interpreter without resolving symlinks. A complete report must contain each pair exactly once, in any order. Missing identities, duplicate pairs and inconsistent summary counts invalidate the report.

`total`, `passed` and `failed` count completed interpreter/case pairs, not modules. A handled interruption (exit `130` with `summary.interrupted: true`) can publish a subset of the plan, including zero completed pairs. The status is `fail` even if every completed pair passed. Unfinished pairs count toward neither `passed` nor `failed`.

The job summary shows counts without package details. `report` gives the absolute path to the JSON file, including on test failure. The action doesn't upload it.

On error, counts and `report` are empty. A previous file may still exist, so use the output rather than a hard-coded path in later steps. Each run stages its report next to the destination and replaces the old file only after checking the new results.

## Offline regression tests

Run `python -I -m unittest discover -s tests -t . -v` from the checkout. For the Action alone, run `python3 -I -m unittest discover -s tests -t . -p test_action.py -v`. The tests execute the embedded Bash block with a recording CLI for controlled reports and the real CLI for validation and missing-interpreter failures. The ownership test installs two local wheels in temporary virtual environments with `--no-index` and checks the same dependency import in both modes. No GitHub runner is required.
