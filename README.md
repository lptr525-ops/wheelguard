# WheelGuard

`pip check` can pass even when `import pandas` fails. WheelGuard tests a built Python wheel in a fresh virtual environment for each dependency version you specify. It runs `pip check`, then imports each module in a separate Python process from outside your source tree.

## Try it

Use Python 3.10 or newer with `venv` and `ensurepip`. From a checkout, run `python -m pip install .` for the `wheelguard` command, or run the script directly. Replace the wheel path and module name with your own:

```sh
python wheelguard.py dist/example-1.0-py3-none-any.whl \
  --import example --import example.io \
  --case 'default=' --case 'next=numpy>=2' --json report.json
```

Each case adds one requirement to the same install as the wheel. An empty requirement leaves dependency selection to pip. Repeat `--python` to test several interpreters with the same artifact. For compiled wheels, choose interpreters that match the wheel tags.

The CLI exits with `0` if every case passes, `1` for a failed case or report write, and `2` for invalid arguments. A failed case does not stop later cases. The JSON report records the failing stage, installed versions when available, elapsed seconds and diagnostics. Review paths and logs before sharing a report.

Use `--no-index --find-links wheelhouse` for local dependencies. WheelGuard ignores inherited pip configuration and `PIP_*` variables. `--timeout` applies to each subprocess and defaults to 120 seconds.

Only run trusted artifacts and dependencies. A virtual environment isolates packages, not code execution. Imports run with your account's permissions. A passing result covers only the modules and environments tested, not the package's full behavior.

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

### Repeat the comparison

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

After setting up Python and building exactly one trusted wheel in `dist/`, add this step. Replace `example` with the import name. Pin the action to a reviewed commit for release workflows.

```yaml
- uses: lptr525-ops/wheelguard@main
  with:
    wheel: dist/*.whl
    imports: example
    cases: |
      default=
      next=numpy>=2
    report: wheelguard.json
```

The composite action uses Bash and the runner's current `python`. It writes the report in the workspace without uploading it. Use a job matrix for multiple Python versions.

## Development

Run `python -I test_wheelguard.py -v`. The offline tests build tiny wheels locally, including one with declared dependencies that install successfully but lack an API the package imports.

For a bug report, include the wheel filename, Python version, OS, command and failing stage. Remove private paths and index URLs. A small fixture that demonstrates the failure makes a useful regression test.

Licensed under [Apache-2.0](LICENSE).
