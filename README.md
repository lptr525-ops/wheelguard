# WheelGuard

`pip check` can pass even when `import pandas` fails. WheelGuard tests a built Python wheel in a fresh virtual environment for each dependency version you specify. It runs `pip check`, then imports each module in a separate Python process from outside your source tree.

## Try it

Use Python 3.10+ with `venv` and `ensurepip`. CI tests CPython 3.10–3.15 on Ubuntu. Windows is experimental. From a checkout, run the script directly or install with `python -m pip install .` and replace `python wheelguard.py` with `wheelguard`.

For a dependency-free pure Python wheel, substitute your wheel path and import name:

```sh
python wheelguard.py dist/example-1.0-py3-none-any.whl \
  --import example --case 'baseline=' --require-owned --no-index --json report.json
```

For a compiled wheel, match the interpreter and platform to the wheel tags. This illustrative Linux x86-64 example needs CPython 3.11 and all dependencies in `wheelhouse`:

```sh
python wheelguard.py dist/example-1.0-cp311-cp311-manylinux_2_17_x86_64.whl \
  --python python3.11 --import example --import example.core \
  --case 'default=' --case 'next=numpy>=2' --no-index --find-links wheelhouse --json -
```

## CLI reference

Pass one existing `PATH.whl`. Options cannot be abbreviated.

| Option | Behavior |
| --- | --- |
| `-h`, `--help` | Print usage and exit. |
| `--version` | Print `wheelguard 0.4.0` and exit. |
| `--import NAME` | Required. Repeat for dotted module names, each in a fresh process. |
| `--require-owned` | Check each import against the input distribution's installed file list. |
| `--python EXECUTABLE` | Repeat to run every case on each interpreter. Defaults to the current Python. |
| `--case LABEL=REQUIREMENT` | Repeat to add cases. Each adds one pip requirement. `--case label=` adds none. Default: `baseline=`. |
| `--redact` | With `--json`, emit only a public count summary. Incompatible with JUnit. See [privacy guidance](PRIVACY.md). |
| `--quiet`, `-q` | Show only failures and the summary. |
| `--junit-xml FILE` | Write JUnit XML to a file distinct from the JSON report. |
| `--json FILE` | Write JSON to a file. With `--json -`, JSON goes to stdout and progress to stderr. |
| `--no-index` | Ignore package indexes. Direct URLs and package code can still use the network. |
| `--find-links DIR` | Repeat for existing local package directories. Does not disable indexes. |
| `--timeout SECONDS` | Limit each subprocess separately. Default 120; must be positive, finite and at most 2147483. |

WheelGuard trims imports and both sides of the first `=` in each case. Labels must be nonempty and unique after trimming. Quote shell operators and spaces. Local requirements such as `--case 'local=./my package'` resolve from the invocation directory. WheelGuard ignores inherited pip configuration and `PIP_*` variables.

Repeated imports, interpreter identifiers and package directories keep their first occurrence. Interpreter names stay as given for `PATH` lookup. Paths become absolute without following symlinks. Whitespace in interpreter paths is significant. A missing executable fails its rows at `venv`; there is no host fallback.

## Results and identity

Each row is keyed by the planned interpreter identifier (`python`) and case label (`case`), not the observed `python_version`. Across machines, explicitly map differing identifiers before comparing. The [comparator](COMPARE.md) matches exact keys only. A changed requirement string makes a matched row noncomparable and blocks the gate.

The JSON report includes the failing stage, installed versions when available and diagnostics. WheelGuard records `wheel_sha256` and `wheelguard_version` at the top level. Each case verifies its temporary wheel copy against the initial digest before pip runs. A mismatch fails that case at `install`. Review paths and logs before sharing a report.

Exit `0` means all cases passed, `1` indicates a failed case, wheel read or report write, `2` means invalid arguments or report paths, and `130` means interruption. A failed case does not stop later cases.

Only run trusted artifacts and dependencies. A virtual environment isolates packages, not code execution. Imports run with your account's permissions. A passing result covers only the modules and environments tested, not the package's full behavior.

## Execution limits

WheelGuard retains the first 32 KiB and last 224 KiB of each child’s combined output, with a truncation notice between them when needed. Private data can still appear at either end. Before sharing, replace local paths such as `/home/demo/project` with `<project>` and private index URLs with `<index>`.

When an import or installation fails and cleanup also fails, `stage` and `details` describe the original failure and `cleanup_error` records the second error. A cleanup failure alone fails the case. For strict namespace checks, a file recorded by the distribution beneath a namespace root counts as a contribution. This does not establish ownership of every module in a shared namespace. Check the specific dotted module if that distinction matters.

After a handled interrupt, WheelGuard returns 130 and attempts to preserve completed cases. If file publication is interrupted it retries once, without re-executing cases. A second interruption, abrupt termination, or an interrupt before initial hashing completes can leave no report. Partial stdout cannot be rolled back. Always check the process exit code and use new output paths for each job.

`--no-index` does not prevent direct URL downloads or network calls made by imported code. To test offline, supply every required wheel locally and disable networking in the runner. Use trusted interpreters and artifacts only.

## Two historical failures

On December 15, 2026, we tested two older macOS arm64 wheels on CPython 3.11.15. Each row used a separate environment. Within each pair only the NumPy version changed.

| Wheel | NumPy | Install | pip check | Import |
| --- | --- | --- | --- | --- |
| pandas 2.1.1 | 1.26.4 | Pass | Pass | Pass |
| pandas 2.1.1 | 2.0.0 | Pass | Pass | `ValueError: numpy.dtype size changed` |
| opencv-python 4.10.0.82 | 1.26.4 | Pass | Pass | Pass |
| opencv-python 4.10.0.82 | 2.0.0 | Pass | Pass | `ImportError: numpy.core.multiarray failed to import` |

These cases were selected from [NumPy #26710](https://github.com/numpy/numpy/issues/26710) and [OpenCV #943](https://github.com/opencv/opencv-python/issues/943#issuecomment-2171817940). The original reports used Python 3.12. This run tests the same version pairs on a different interpreter. It does not estimate how often imports fail or describe current releases.

[Benchmark data](benchmark.json) includes wheel hashes, installed versions and the last diagnostic line from each case. Local paths and full tracebacks are omitted.

### Repeat the comparison (illustrative)

Use Python 3.11 on an arm64 Mac with a new, empty `wheelhouse` directory. The historical packages below are test inputs, not recommended versions for a new environment.

```sh
python3.11 -m pip download --only-binary=:all: -d wheelhouse \
  pandas==2.1.1 opencv-python==4.10.0.82 numpy==1.26.4 \
  python-dateutil==4.0.0 pytz==2026.6 tzdata==2026.6
python3.11 -m pip download --only-binary=:all: -d wheelhouse numpy==2.0.0

python3.11 wheelguard.py wheelhouse/pandas-*.whl --import pandas \
  --no-index --find-links wheelhouse --case control=numpy==1.26.4 \
  --case candidate=numpy==2.0.0 --json pandas.json

python3.11 wheelguard.py wheelhouse/opencv_python-*.whl --import cv2 \
  --no-index --find-links wheelhouse --case control=numpy==1.26.4 \
  --case candidate=numpy==2.0.0 --json opencv.json
```

Run the two checks separately. Each should exit `1` with a passing control and a candidate failure at `import`. An install failure does not reproduce the incident.

## GitHub Actions

After setting up Python and building exactly one trusted wheel in `dist/`, add this step. Replace `example` with the import name. The example pins the 0.4 Action implementation. See the [consumer recipes](RECIPES.md).

```yaml
- uses: lptr525-ops/wheelguard@5ce61d4bd437764932802aaf686e68919fcc0f91
  with:
    wheel: dist/*.whl
    imports: example
    cases: |
      default=
      next=numpy>=2
    report: wheelguard.json
```

The composite action uses Bash and the runner's current `python`. It writes the report in the workspace without uploading it. Use a job matrix for multiple Python versions.

## Checkout-only tools

Installation provides only the `wheelguard` command. The seven companion scripts have experimental output formats. See [wheel inspection](INSPECT.md), [matrix plans](MATRIX.md), [CI gates](CONTRACTS.md), [report comparison](COMPARE.md), [constraints](CONSTRAINTS.md), [diagnostics](DIAGNOSTICS.md) and [benchmark replay](REPLAY.md).

See the [Action guide](ACTION.md), [migration notes](MIGRATION.md) and [changelog](CHANGELOG.md).

See the [report schema](schemas/report-v1.json), [example reports](fixtures/report-v1/manifest.json) and [1.0 roadmap](ROADMAP.md).

## Privacy and reporting

Read [PRIVACY.md](PRIVACY.md) before sharing logs or reports. See [SECURITY.md](SECURITY.md) for private reporting guidance.

## Development

`wheelguard.py` is the CLI. The seven checkout-only commands live in `tools/`, the regression suite in `tests/`, and fixture generators in `scripts/`. For example, run `python tools/wg_inspect.py dist/*.whl` from the repository root.

Run `python -I -m unittest discover -s tests -t . -v` from the checkout. The offline tests build tiny wheels locally, including one with declared dependencies that install successfully but lack an API the package imports.

For a bug report, include the wheel filename, Python version, OS, command and failing stage. Remove private paths and index URLs. A small fixture that demonstrates the failure makes a useful regression test.

Licensed under [Apache-2.0](LICENSE).
