# Check a wheel before installation

Run the standalone checker from a checkout with Python 3.10 or newer. It reads ZIP members directly, without extracting files, importing wheel code or contacting an index.

```sh
python3 -I tools/wg_inspect.py dist/example-1.0-py3-none-any.whl
python3 -I tools/wg_inspect.py --json dist/*.whl > inspection.json
```

Exit status is `0` if all wheels pass, `1` if any wheel fails or cannot be read, and `2` for CLI usage errors. A bad wheel does not stop the batch.

JSON contains a `results` array in argument order. Each result gives `path`, `status`, `files` (unique non-directory paths), `verified` (matching hashes), `metadata` and `issues`. Each issue has a `code`, `member` (empty for archive-level errors) and `message`. Metadata includes declared dependencies, which may contain private URLs. Review reports before sharing.

## Reading failures

- For `name`, `version` or `dist_info_name`, check the build configuration and whether someone renamed the wheel. The checker normalizes project punctuation and accepts equivalent trailing release zeros. It does not implement all PEP 440 equivalences.
- For `tag_mismatch`, compare the filename with every `Tag` in `WHEEL`. For example, `py2.py3-none-any` needs both `py2-none-any` and `py3-none-any`.
- For `record_missing` or `record_stale`, check whether a packaging step changed the file list after generating `RECORD`. Skip directory entries. For `record_signature`, remove the row for `RECORD.jws` or `RECORD.p7s`; wheel signatures must stay outside `RECORD`.
- For `hash_mismatch`, compare the artifact with a known build. Rebuild from trusted sources rather than copying the reported hash into `RECORD`. The checker accepts fixed digests of at least 256 bits available through `hashlib`. It checks sizes when supplied.

A pass establishes internal consistency, not authenticity, installability or runtime compatibility. The checker does not verify signatures or resolve dependencies. It reads payloads in 1 MiB chunks and rejects `METADATA` or `WHEEL` over 16 MiB each. It does not bound total decompression work or memory for the file list.

Run the offline tests with `python3 -I -m unittest discover -s tests -t . -p test_inspect.py -v`.
