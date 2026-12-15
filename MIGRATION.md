# Moving to WheelGuard 0.2

Existing commands need no new flags. Check the installed command with `wheelguard --version`. Keep the input wheel unchanged until the run finishes. If a case fails at `install` because the copy's SHA-256 differs, finish the build and rerun against a single artifact.

Older reports remain readable. Let readers accept extra fields in schema version `1`. Treat missing `wheel_sha256` or `wheelguard_version` as unknown. A filename alone cannot verify which bytes were tested. If a gate requires that evidence, rerun the check with 0.2 rather than filling in historical values.

Keep interpreter identifiers and case labels consistent when [comparing reports](COMPARE.md). Map different interpreter identifiers explicitly across machines. A matching Python version alone is insufficient, and a changed requirement blocks comparison under the same label.
