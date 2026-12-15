# Replay the NumPy import benchmark offline

Run these commands from the checkout with the seven wheels listed in `benchmark.json`. Supply one directory or several. Each wheel must appear exactly once, directly in a supplied directory. The script ignores non-wheel files.

```sh
python3.11 -I tools/wg_replay.py --verify-only wheelhouse
python3.11 -I tools/wg_replay.py --run wheelhouse > replay.json
```

For separate downloads, replace `wheelhouse` with `pandas numpy2 opencv`. The default mode verifies without extracting packages or running their code. `--benchmark FILE` selects a different manifest with the same control and candidate structure.

Verification checks the SHA-256 digests, wheel identities, exact CPython version and platform, and each case’s package versions. The recorded host was CPython 3.11.15 on Darwin 26.5.1 arm64. Its `ensurepip` bundle supplied pip 24.0 and setuptools 79.0.1. The manifest records their versions but no hashes. An interpreter without the matching bundled wheels cannot replay this benchmark.

Only use `--run` with trusted wheels and a trusted manifest. Isolated Python is not a sandbox. Each case unpacks the selected wheels into fresh temporary directories and checks the distribution inventory before running the bundled `pip check`. Each import runs separately with `-I -S`. The script makes no installs or index requests. It tests the recorded imports, not pip’s resolver or installation process. It does not support input wheels with `.data` relocation or `.pth` hooks. Set `--timeout SECONDS` to change the 120-second limit per child process.

Read the JSON `mode` before interpreting `ok`. Verification leaves `results` empty. In run mode, success requires both controls to import and both candidates to fail at import with the recorded exception type and message. A failed dependency check, timeout or unexpected pass counts as a mismatch. Each result includes the expected outcome and the observed stage. Exit codes are 0 for a match, 1 for verification or replay failure and 2 for invalid arguments.

Run the offline fixture tests with `python3.11 -I -m unittest discover -s tests -t . -p test_replay.py -v`. They use tiny synthetic wheels and a stand-in for pip, so they do not require the historical downloads.
