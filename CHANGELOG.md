# Changelog

## 0.3.0

- Preserve the primary failure if temporary environment cleanup fails, and record a separate `cleanup_error`.
- Retry interrupted file publication once and recheck local input aliases before replacing a report.
- Write JUnit before streaming JSON, so a closed pipe does not discard the XML report.

## 0.2.0

- `wheelguard --version` prints `wheelguard 0.2.0`.
- New JSON reports include `wheel_sha256` and `wheelguard_version`. The schema version remains `1`.
- Each case checks a temporary wheel copy against the initial SHA-256 before installation. A mismatch fails at `install`.

- The [report schema](schemas/report-v1.json) and [recorded examples](fixtures/report-v1/manifest.json) define the version 1 format.

See [migration notes](MIGRATION.md) for older reports.
