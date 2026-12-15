# WheelGuard caller recipes

Use trusted wheels and build inputs. Installing a wheel and importing its modules runs code. `no-index` tells pip to ignore indexes; it does not disable networking.

## Local wheelhouse

[Consumer](.github/workflows/consumer.yml) builds synthetic wheels in one job. A fresh Ubuntu job downloads the bundle without checking out WheelGuard or the package source. The good wheel imports `supportlib` from `bundle/local wheels`. Pass the exact filename when its directory contains literal brackets.

```yaml
- id: check
  uses: lptr525-ops/wheelguard@5ce61d4bd437764932802aaf686e68919fcc0f91
  with:
    wheel: 'bundle/candidate [good]/consumerdemo-1.1-py3-none-any.whl'
    imports: consumerdemo
    require-owned: true
    no-index: true
    find-links: bundle/local wheels
    report: consumer report.json
- if: always() && inputs.share && steps.check.outputs.report != ''
  uses: actions/upload-artifact@b7c566a772e6b6bfb58ed0dc250532a479d7789f
  with:
    name: consumer-report
    path: ${{ steps.check.outputs.report }}
    if-no-files-found: error
```

Declare `share` as a boolean dispatch input, default `false`. Reports can contain local paths, installed versions and diagnostics. The upload step can run after a failed import. It skips runs that produced no fresh report, even if an old file exists at the requested path.

In **Actions → Consumer → Run workflow**, choose `all` for normal contract tests. The caller checks the original step outcome and outputs, including zero and multiple glob matches. For release evidence, run `good`, `broken` and `repaired` separately at the same revision with `share` enabled. Expect green, red, green. In the red run, verify that the assertion step passed: installation succeeded and `consumerdemo.missing` failed at import. Save the three run links, reports and Action commit. This fixture tests integration, not adoption by another project.

## Compiled wheels on two Python versions

Add this job under `jobs:` on Ubuntu. Each runner downloads one matching binary wheel from PyPI, then checks the compiled extension offline. A missing binary fails the download rather than falling back to a source build. For your own package, substitute a trusted build artifact for the download and change the import.

```yaml
compiled:
  runs-on: ubuntu-latest
  strategy:
    fail-fast: false
    matrix:
      python: ['3.11', '3.12']
  steps:
    - uses: actions/setup-python@ece7cb06caefa5fff74198d8649806c4678c61a1
      with:
        python-version: ${{ matrix.python }}
    - run: python -m pip download --only-binary=:all: --no-deps --dest dist MarkupSafe==3.0.2
    - uses: lptr525-ops/wheelguard@5ce61d4bd437764932802aaf686e68919fcc0f91
      with:
        wheel: dist/*.whl
        imports: markupsafe._speedups
        require-owned: true
        no-index: true
```

## A comparison that blocks release

From the WheelGuard checkout, use a new directory and the same interpreter for both reports. The candidate must fail the import, not the install. The final command deliberately exits `1` for a `regression`; exit `2` means the comparator could not evaluate the reports.

```bash
set -e
work=$(mktemp -d)
python3 -I scripts/consumer_fixture.py "$work/bundle"
check() {
  python3 -I wheelguard.py --no-index --find-links "$work/bundle/local wheels" \
    --require-owned --import consumerdemo --json "$work/$1.json" \
    "$work/bundle/candidate [$1]/consumerdemo-$2-py3-none-any.whl"
}
check good 1.1
rc=0
check broken 1.2 || rc=$?
test "$rc" = 1
python3 -I - "$work/broken.json" <<'PY'
import json, sys
from pathlib import Path
row, = json.loads(Path(sys.argv[1]).read_text())['results']
assert row['stage'] == 'import' and "No module named 'consumerdemo.missing'" in row['details']
PY
python3 -I tools/wg_compare.py "$work/good.json" "$work/broken.json"
```

To test the repair, run `check repaired 1.3` in the same shell before the final comparison and compare `broken.json` with `repaired.json` instead. The [comparator](COMPARE.md) reports `recovery` and exits `0`.
