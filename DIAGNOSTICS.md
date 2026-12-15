# Triage a WheelGuard report offline

Use Python 3.10 or later. The reader needs only the standard library and the saved JSON. It never opens the wheel, runs an interpreter named in a report or contacts a package index.

```sh
python3 -I tools/wg_diagnostics.py benchmark.json
python3 -I tools/wg_diagnostics.py wheelguard.json --json > triage.json
python3 -I -m unittest discover -s tests -t . -p test_diagnostics.py -v
```

Use a different output file from the input. The shell truncates a redirection target before Python starts. Review the evidence before sharing it: diagnostic lines can contain private paths or index URLs.

## Read the result

The checked-in benchmark has two passes and two failures. The pandas candidate reports a NumPy dtype size mismatch (`numpy-size-mismatch`). Compare the extension’s build headers with runtime NumPy. The OpenCV candidate reports `numpy.core.multiarray failed to import` (`numpy-multiarray`). That message alone does not establish an ABI mismatch. Check earlier loader output and whether NumPy imports on its own.

The reader counts each failure once. It groups cases by stage and category, largest group first, then by stage and category for ties. Within each group, cases follow input order. Text shows the next check and quotes report values. JSON contains `passed`, `failed` and `groups`. Each group has `stage`, `category`, `action` and `cases`. Each case records the wheel, case label, Python executable and version when available, and one trimmed evidence line. Missing interpreter fields and empty evidence appear as `null`. The zero-based `run` and `result` indices correspond to `[run:result]` in text. For a single report, `run` is 0. Use these indices to look up the original traceback and installed packages.

## How the reader chooses a signal

A leading WheelGuard timeout, negative exit code or missing import completion marker takes precedence over partial output. Otherwise the reader matches complete diagnostic lines within the reported stage. At import it checks only the last nonblank line, so an earlier exception in a chain cannot override the final one. It recognizes missing modules, unavailable names, selected native loader messages and specific NumPy messages. A missing module need not be the requested module.

At setup the reader checks for an unavailable interpreter. At install it checks wheel tags, Python requirements, resolver conflicts and missing candidates in that order. At `check` it looks for missing requirements before version conflicts. The last matching line for the selected rule supplies the evidence. One signal cannot describe every problem in a pip log. An unrecognized error stays `unclassified` with a stage-specific next check, including for inventory and cleanup failures. No category identifies a package at fault.

The input must be a UTF-8 WheelGuard report with a wheel name and nonempty `results`, or a nonempty `runs` array of such reports. Each row needs `case`, `status`, `stage` and `details`. Passes must be `complete`. The reader exits 0 after summarizing valid input, even when cases failed. Use WheelGuard’s exit code for CI gating. Unreadable files, malformed JSON and invalid required fields produce an error on stderr and exit 2 without a partial summary.
