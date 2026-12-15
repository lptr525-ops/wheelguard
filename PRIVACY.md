# Sharing WheelGuard results

Treat normal JSON, XML and console logs as private. They can include absolute paths, account names, dependency requirements, package inventories and diagnostics from imported code. Quiet mode still prints failures. A file name or wheel digest can also identify an internal project.

## Share counts only

From a checkout containing this change, use a new output path:

```sh
python wheelguard.py dist/example-1-py3-none-any.whl --import example \
  --redact --json summary.json
```

This example uses a placeholder wheel. The CLI writes a separate `wheelguard-public-summary-v1` format containing only planned, completed, passed, failed and remaining counts and an interruption flag. It omits identifiers and free text. It does not produce a normal schema 1 report or replace the original evidence required by release checks. Check the exit status and inspect the file before sharing. A previous file may remain after a failed write.

This option suppresses per-case progress, rejects JUnit output and does not sanitize command history, invalid arguments, other programs, existing files or the composite Action. The Action produces a full report. Keep report uploads disabled unless the intended audience can see every field. Prefer `.wheelguard-private/` for local reports. Git ignores that directory, but ignore rules do not remove tracked files or block manual uploads.

## Run trusted packages only

A virtual environment separates installed dependencies, not processes or files. WheelGuard invokes pip and runs imports with the caller’s permissions. Child processes inherit much of the host environment. Run checks in a disposable runner without personal files, cloud credentials or access to production services. Use a prepared wheelhouse and a runner with networking disabled when offline execution matters. `--no-index` alone does not disable networking.

Use a minimal synthetic fixture instead of posting a private wheel. Review file names and screenshots as well as the report before sending anything.
