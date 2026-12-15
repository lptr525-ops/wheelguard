# Running a WheelGuard matrix

Run the matrix tool from the repository root. The runner needs Python 3.10 or newer and uses only the standard library. Run it only with trusted plans, interpreters and packages. A virtual environment is not a sandbox.

Save this as `plan.json` next to `dist/` and `wheelhouse/`. Substitute your own wheel filenames and import names.

```json
{
  "defaults": {
    "pythons": ["python3.11", "python3.12"],
    "cases": {"control": "numpy==1.26.4", "candidate": "numpy==2.0.0"},
    "find_links": ["wheelhouse"],
    "no_index": true,
    "timeout": 120
  },
  "tests": {
    "arrays": {
      "wheel": "dist/arrays-1.0-py3-none-any.whl",
      "imports": ["arrays", "arrays.io"]
    },
    "reader": {
      "wheel": "dist/reader-1.0-py3-none-any.whl",
      "imports": ["reader"],
      "pythons": ["python3.11"],
      "cases": {"baseline": ""}
    }
  }
}
```

```sh
python3 -I tools/wg_matrix.py plan.json --dry-run
python3 -I tools/wg_matrix.py plan.json --only arrays --json arrays.json
python3 -I tools/wg_matrix.py plan.json --json results.json
```

The preview prints the effective settings and counts five environments. `arrays` uses four interpreter/case pairs. WheelGuard checks both imports in each environment. `reader` uses one pair and adds no dependency pin. Repeat `--only NAME` to select several tests. They run once each in file order.

## Plan rules

`tests` must contain at least one named test. Each test needs one literal `wheel` path and a nonempty list of dotted `imports`. All fields except `wheel` can come from `defaults`. A test replaces a default field in full, including `cases`. Duplicate JSON keys and unknown fields are errors.

Wheel paths, `find_links` directories and interpreter paths such as `./env/bin/python` are relative to the plan. On Windows, use `./env/Scripts/python.exe`. Bare interpreter names use `PATH`. The runner checks all wheels and directories before starting, even for unselected tests. A dry run does not execute interpreters or inspect wheel contents.

Omit `pythons` to use the current interpreter. `cases` maps each label to one pip requirement or an empty string. Labels cannot contain `=`. Without `cases`, the runner uses `{"baseline": ""}`. Pip interprets requirement strings in a temporary directory, so avoid relative paths inside them.

The matrix defaults to `no_index: true`, unlike the standalone WheelGuard CLI. Supply local dependencies through `find_links` or set `no_index` to `false` to allow indexes. Disabling indexes does not block direct URLs or network access by package code. `timeout` defaults to 120 seconds per WheelGuard subprocess step, not per test.

## Reading results

The runner calls the sibling CLI once per selected test and continues after failures. `--json FILE` replaces a report in an existing directory relative to the caller. With `--dry-run` it saves the preview instead. Reports may contain local paths and diagnostics.

`summary` counts planned, passed, failed and unreported environments. `failures_by_stage` groups failed rows by stage. `errors` counts tests with runner or report problems. For example, a missing interpreter normally produces a `venv` failure, while a missing child report leaves all its environments unreported. Look under `tests` for the original result rows or an error and the last 4096 bytes of child output when available.

Exit codes: `0` for a successful preview or all passes, `1` for failures or report errors, `2` for invalid arguments or plans. Run the offline regression suite with `python3 -I -m unittest discover -s tests -t . -p test_matrix.py -v`.
