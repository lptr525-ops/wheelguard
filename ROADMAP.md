# WheelGuard 1.0 release roadmap

Proposed maintainer plan · 15 December 2026 · Baseline: [`1bf4bea`](https://github.com/lptr525-ops/wheelguard/commit/1bf4beaf28b47dee351cd1d934f408b07d6f500d)

## The promise

A maintainer should be able to take the wheel they intend to ship, specify the environments and imports they care about, and trust a green result. If one environment never ran, an import exited early, or a report belongs to yesterday’s build, the release job must not turn green.

A concrete acceptance test: build a wheel with a declared dependency range that permits two versions. Both install and pass `pip check`. The old dependency lacks an API the wheel imports. WheelGuard must identify that case at `import`, finish the other case, return `1`, and tell the same story in JSON, JUnit and GitHub Actions. Replace the broken wheel with a fixed build and repeat. Both cases must now pass, with no change to the test plan.

**Release rule:** ship when the supported interfaces, real installations and rollback procedure have evidence. A calendar date, a certain number of commits, or a large test count cannot substitute for a failed check.

[Baseline](#baseline) · [Scope](#scope) · [Milestones](#milestones) · [Acceptance suite](#acceptance-suite) · [Field trials](#field-trials) · [Release procedure](#release-procedure) · [Decision record](#decision-record)

## Baseline

| Evidence at planning time | What it establishes | What it does not establish |
| --- | --- | --- |
| [v0.1.0](https://github.com/lptr525-ops/wheelguard/releases/tag/v0.1.0) at `c300a73` | GitHub release with a wheel, source distribution and SHA-256 file | Availability on a package index or compatibility guarantees for 1.x |
| [CI run 49554681057](https://github.com/lptr525-ops/wheelguard/actions/runs/49554681057) | Six passing Ubuntu jobs for CPython 3.10–3.15, including the installed CLI and local Action | Native Windows behavior or a downstream repository using the remote Action |
| Local audit at `1bf4bea` | The final verifier reported 286 tests passing on macOS on each of 3.11, 3.14 and 3.15. The last commit added two test methods, with no production change. | All OS and interpreter combinations, or a representative field failure rate |
| [Recorded benchmark](benchmark.json) and [replay instructions](REPLAY.md) | Two selected import failures and two controls, with hashes for seven wheels on CPython 3.11.15, macOS arm64 | Portability to arbitrary Python builds. Exact replay also depends on the recorded `ensurepip` bundle. |
| [Packaging](pyproject.toml), [CLI](wheelguard.py), [Action](action.yml) | The distribution installs only `wheelguard`. Seven companion scripts live in the checkout. The producer already writes `schema_version: 1`. | A supported library API, installed companion commands or a published machine-readable schema contract |

The [README](README.md) currently directs contributors to one test file; [CI](.github/workflows/test.yml) uses discovery. The README also omits exit `130` and shows an Action reference to `main`. Fix those differences before recruiting pilots. There is no verified downstream adoption count in this baseline.

## Scope

### What 1.x will support

| Interface | Compatibility promise | Outside the promise |
| --- | --- | --- |
| Installed `wheelguard` command | Existing flags, documented defaults, repeated options, process exits and meaning of a completed case | Exact prose, whitespace, timings, stack traces and Python imports of internal functions |
| JSON schema 1 | Required fields, types, case identities, stage meanings, completeness rules and interrupted runs | Byte-for-byte output, key order and unrecognized optional fields |
| JUnit XML | One testcase per planned interpreter/case pair, stable identity, failures and skipped counts | Rendering or sorting in every third-party viewer |
| Composite Action | Documented inputs, outputs, status meanings and path behavior on supported runners | Providing Python, building project wheels or uploading artifacts automatically |
| Distribution | A wheel and sdist built from the same revision, checksums, install guide and version-specific source | Prebuilt binaries for the packages under test |

Keep the core free of third-party runtime dependencies unless a documented compatibility problem justifies a change. Continue using target-interpreter `venv`, `ensurepip` and pip. Do not write a second dependency resolver.

### What stays experimental

The seven scripts remain available from the tagged source. Test each against real CLI output, document its own exit codes and label its independent output format experimental. Reserve the right to revise those formats before separately promoting them. The main CLI must work without any of these files.

| Script | Required interoperability check before 1.0 |
| --- | --- |
| [tools/wg_contracts.py](CONTRACTS.md) | Accept a complete passing producer report. Reject missing pairs and interrupted reports. Check requested coverage against observed interpreters. |
| [tools/wg_compare.py](COMPARE.md) | Reordering results must not create regressions. Removing a case must never count as a recovery. |
| [tools/wg_matrix.py](MATRIX.md) | Job labels survive aggregation, even when two jobs have identical settings. Cross-check preview counts against actual child runs. |
| [tools/wg_inspect.py](INSPECT.md) | Inspect WheelGuard’s own built wheel and a known-good compiled fixture. A deliberately inconsistent fixture must produce an actionable reason. |
| [tools/wg_constraints.py](CONSTRAINTS.md) | Export a selected inventory, install from a local fixture set with those constraints and compare observed versions. Explain why constraints are not a lockfile. |
| [tools/wg_diagnostics.py](DIAGNOSTICS.md) | Classify recorded failure lines by stage. Preserve an unknown category rather than guessing an ABI cause from a generic import error. |
| [tools/wg_replay.py](REPLAY.md) | Check a manifest without importing anything by default. A mismatch in platform, bundled tooling or artifacts must be distinct from a reproduced failure. |

Defer a hosted dashboard, AI-generated fixes, remote execution, automatic dependency range discovery, parallel schedulers, alternative installers and a public Python API. Reconsider only when a pilot identifies a concrete blocked release. Star counts and grant applications do not enter release decisions.

### Supported environments

Proposed policy, not a claim about current coverage:

- **Tier 1 CLI:** CPython on Linux x86-64 and macOS arm64. At beta, list each supported Python minor explicitly. Test the oldest and newest supported minors on both systems on every PR; run every advertised pair nightly and on every candidate. Keep the six current Ubuntu lanes until a documented decision changes them.
- **Tier 1 Action:** GitHub-hosted Ubuntu x86-64 with Bash and a caller-provided `python`. Test an external consumer pinned to a full commit SHA, not only `uses: ./`.
- **Windows x86-64:** experimental until native runners pass path, timeout, child cleanup, interruption, locked output and installed-command tests. Do not infer Windows support from mocked platforms. If unfinished at beta, document the limitation and ship without a Windows guarantee.
- **Other targets:** Linux arm64, alternative Python implementations, prerelease interpreters, self-hosted Action environments and containers are best effort until individually qualified. A target wheel must match each interpreter used to install it.

Before beta, reconcile `requires-python`, the support table, classifier metadata and CI with the [CPython support schedule](https://devguide.python.org/versions/). Distinguish a technically installable old interpreter from a maintained one. Do not drop a Python minor in a patch release. Announce retirements in advance and specify the last supported WheelGuard version.

## Milestones

These are proposed checkpoints. No milestone below is marked complete on the strength of an earlier release. Use the version numbers to communicate changes, not to create empty releases. Estimates assume one experienced maintainer working full-time and access to the listed runners. Pilot recruitment and feedback can extend the calendar.

| Checkpoint | Effort estimate | Depends on | Decision |
| --- | ---: | --- | --- |
| 0.2 · Contracts | 4–6 maintainer days | Current `main` | Can a user predict the result and parse it correctly? |
| 0.3 · Execution | 6–10 days | 0.2 case model | Can a case fail or stop without yielding a false pass? |
| 0.4 · Consumer workflows | 5–8 days | 0.2 schema, 0.3 completion semantics | Can another repository adopt the Action without a checkout of WheelGuard? |
| 0.5 · Evidence and portability | 6–10 days | 0.3 runner, 0.4 consumer harness | Do the claims hold on the support matrix and on known failures? |
| 1.0.0b1 · Public beta | 3–5 days plus at least 14 calendar days of field use | All earlier gates | Do independent maintainers understand and trust the result? |
| 1.0.0rc1 · Release candidate | 2–4 days plus at least 7 calendar days on the last candidate | Beta feedback resolved | Can we ship and recover from a bad release? |
| 1.0.0 · General availability | 1–2 days | Signed decision record | Are the published files the ones we tested? |

Total engineering estimate: 27–45 maintainer days before unplanned fixes. Allow roughly 9–13 calendar weeks if observation periods run sequentially. Start recruiting pilot repositories during 0.2; they are the least predictable dependency. Work on fixture curation and platform provisioning can overlap implementation.

### 0.2 · Write down the contract before changing it

- [ ] **C01 · Freeze current examples.** Capture reports from the released CLI and current `main` for pass, mixed results, missing interpreter, import failure and interruption. Replace machine-specific values with explicit placeholders. Keep raw originals private. Record generating revision, command and expected exit alongside each fixture.
- [ ] **C02 · Publish the interface table.** Generate an option inventory from `--help`; test it against parser behavior. Document `--case label=`, repetitive flags, interpreter path identity, whitespace, duplicate labels, local requirements, `--json -`, `--quiet`, `--junit-xml`, `--no-index`, `--find-links`, `--require-owned` and per-subprocess `--timeout`. Give copyable examples for compiled and pure Python wheels.
- [ ] **C03 · Write `schemas/report-v1.json`.** Start from `make_report`, not a hand-designed replacement. Use [JSON Schema 2020-12](https://json-schema.org/draft/2020-12). Keep structural validation in the schema and cross-row arithmetic in executable checks. A test-only validator may be a development dependency. Accept unknown additive fields; refuse unsupported schema majors in release gates.
- [ ] **C04 · Define stable identity.** Within a run, use the resolved plan’s interpreter identifier plus case label. Record observed interpreter version separately. Across machines, require an explicit mapping for nonmatching interpreter labels. Never silently equate a missing interpreter with the host Python. Define when two cases with the same label but changed requirements are comparable.
- [ ] **C05 · Identify the artifact.** Add the tested wheel’s SHA-256 and WheelGuard version to new reports as additive metadata. Read in bounded chunks. Verify the identity used by each case; fail clearly if the file changes mid-run. Consumers may read older reports but must not claim verified provenance from missing metadata.
- [ ] **C06 · Correct support and setup docs.** Link the seven guides, describe installed versus checkout-only commands, document exits including `130`, replace moving-branch release examples with a tested SHA, and make full test discovery the contributor default. Add a changelog and a short migration page.

Exit evidence: a clean checkout can generate the fixtures, validate them with the proposed schema and show that a supported older consumer still reads the additive output. Every documented command is exercised in CI or explicitly labeled illustrative.

### 0.3 · Make incomplete execution impossible to mistake for success

- [ ] **E01 · Trace a case end to end.** Cover `venv`, `install`, `inventory`, `check`, `import`, `cleanup` and `complete`. Preserve the original failing stage if cleanup also fails. Surface cleanup trouble separately. Test a first case failure followed by a later success.
- [ ] **E02 · Verify import completion.** Keep independent processes and per-import receipts. Exercise an early `SystemExit(0)`, a real missing module, verbose output, a module that suppresses stdout, a dependency-only import, namespace packages and an extension module. Define exactly what ownership means for shared namespaces. If ownership cannot be established, explain why rather than passing strict mode.
- [ ] **E03 · Bound work and cleanup.** Use a monotonic deadline per subprocess. Test stalls before the first output, after output closes and during import. Confirm timed-out workers and their child processes are gone, that later cases still run, and that temporary directories are removed. Add an opt-in total run budget only if a pilot needs it.
- [ ] **E04 · Preserve evidence on interruption.** Exercise Ctrl-C before execution, after one success, during a failure and while writing output. For a handled interruption, prefer `130`, completed rows and explicit unfinished counts. Document that abrupt process termination cannot guarantee a report. Never describe a skipped case as passing.
- [ ] **E05 · Exercise output failure.** Test a full or unwritable destination, a broken stdout pipe, identical paths, hard links, symlinks and a directory where a file is expected. Preserve input wheels and local case archives. Stage each output beside its destination. If XML succeeds but JSON fails, keep the successful file and return nonzero. Do not promise a transaction across both files.
- [ ] **E06 · Control report size and disclosure.** Establish a documented capture limit, preserve the diagnostic tail and indicate truncation. Keep `--json -` parseable even with noisy child output. Provide guidance for sharing reports without private paths or package index details. Test with synthetic placeholders, never real account data.
- [ ] **E07 · Document isolation boundaries.** Use trusted wheel and interpreter inputs. Explain that `venv` isolates installed packages, not arbitrary code. `--no-index` disables package indexes, not direct URLs or networking by installed code. Demonstrate an offline path with all dependencies in a local wheelhouse and the test runner’s network disabled.

Exit evidence: every applicable failure row in the acceptance suite passes on both Tier 1 systems. A repeated timeout/interruption test leaves no owned workers or scratch environments behind. Any remaining platform exception is documented before the beta support freeze.

### 0.4 · Make the consumer workflow independently testable

- [ ] **A01 · Maintain a small consumer repository or fixture project.** Build one trusted wheel, install the candidate Action by immutable SHA in a separate workflow, and consume its outputs in a second step. Test paths with spaces, literal brackets, a zero-match glob and a multi-match glob. Keep build and test jobs separate enough that source-tree imports cannot mask missing wheel files.
- [ ] **A02 · Cross-check the actual plan.** Compare the exact set of expected interpreter/case pairs with the report, not just the row count. Deduplicate interpreters consistently with the CLI. Reject a duplicate row that replaces a missing pair even when totals look correct. A nonzero child exit must never produce a green step.
- [ ] **A03 · Freeze Action status semantics.** Preserve `status`, `exit-code`, `report`, `total`, `passed` and `failed`. Define `total` as completed pairs for a valid interrupted report. For unusable reports, expose `error` with no file or count outputs. If a prior report exists, downstream steps must not mistake it for a new one. Test the `always()` path.
- [ ] **A04 · Decide parity explicitly.** Add a strict ownership input to the Action, defaulting to the CLI’s permissive behavior. Test both paths with a dependency that imports successfully. Keep JUnit generation CLI-only until an Action consumer needs it. Document why `--json -` has no file-output equivalent in the Action.
- [ ] **A05 · Test public workflows.** Provide three working recipes: local wheelhouse, a multi-version compiled-wheel job and an intentionally failing comparison. Pin each Action example to a reviewed commit. Demonstrate `if: always()` and publishing only the fresh report output when the caller chooses to share it.
- [ ] **A06 · Exercise the companion tools together.** Generate fresh producer reports, pass them to the seven tools where applicable and run the interoperability checks above. Keep the recorded benchmark manifest separate from the CLI’s report schema. Document how an incomplete comparison blocks a release.

Exit evidence: one external-style workflow passes with a good wheel, fails for the intended import error with the bad wheel, then passes after the fix. Archive permalinks or saved logs, the exact Action SHA and the reports for all three runs. An internal fixture proves integration, not independent adoption.

### 0.5 · Establish a credible compatibility record

- [ ] **B01 · Build a portable reference set.** Store tiny, source-built fixtures for successful imports, package metadata errors, install conflicts, missing dependencies and runtime-only API mismatches. Include a native extension built from project-controlled source. Generate artifacts per platform; do not assume a Mac wheel can run on Linux.
- [ ] **B02 · Keep the historical record reproducible.** Retain the existing immutable four-case manifest. Add a separate Linux manifest with its own interpreter, platform, pip, seed versions and wheel hashes. Verify the manifest before execution. Report unavailable environments as unavailable, never as a pass. Do not redistribute third-party binaries without confirming permission.
- [ ] **B03 · Evaluate known incidents fairly.** Curate at least eight independent, sourced incidents across at least four distributions with a working control for each. Include both native and pure Python failures. Count an incident once regardless of how many Python versions exhibit it. Reserve at least two incidents until the implementation has been frozen for evaluation. Record inclusion and exclusion reasons.
- [ ] **B04 · Measure error rates correctly.** For each incident record the expected failing stage, actual stage, error evidence, control outcome and whether `pip check` alone caught it. Publish raw counts for missed failures, false failures on controls, incorrect stages and unavailable cases. Require zero wrong outcomes on the agreed reference set and no missing mandatory fixture. Never extrapolate a universal detection rate from selected incidents.
- [ ] **B05 · Measure resource costs.** Compare the candidate to `v0.1.0` using the same runner, prebuilt wheelhouse, Python version and cache policy. Run one warm-up then 20 measured runs for a single case and a four-case plan. Alternate baseline and candidate. Record median and p95 duration, peak memory of the CLI, captured output and temporary disk use. Separate cold downloads from offline execution. Investigate a median slowdown over 15% or p95 slowdown over 25%; require a rationale and maintainer sign-off before accepting one.
- [ ] **B06 · Make CI predictable.** Track skips by case ID and reason. Pin the major environment inputs in the recorded run, capture runner architecture and pip versions, and separate network-dependent checks from blocking offline tests. Investigate every unexplained flake; rerunning to green is not a fix. Keep native Windows results separate until promotion.

Exit evidence: reference fixtures, held-out results, raw performance samples and a public support matrix for the same revision. The thresholds above are proposed engineering budgets, not measured performance today.

## Acceptance suite

Each ID names a behavior to prove. Existing tests may already cover parts of a row. Link them before writing more. New cases need a failing baseline example or a documented compatibility rule, plus the smallest fixture that distinguishes the correct result.

| ID | Trigger | Required observation |
| --- | --- | --- |
| T01 | One valid wheel, one valid module, baseline case | Exit `0`; exactly one complete row and one import receipt |
| T02 | Two interpreters, two cases, repeated imports | Four unique pairs; module count never inflates case count |
| T03 | Same job settings under two distinct plan names | Both names appear in preview and results, each executed once |
| T04 | Repeated identical interpreter argument | One interpreter entry; preserve distinct valid path spellings under the documented rules |
| T05 | Missing interpreter followed by an available one | Exit `1`; first row `venv`, second row completes |
| T06 | Unsatisfiable dependency | `install` fails, no claim about import compatibility |
| T07 | Installed package metadata conflict | `check` fails before attempted imports; preserve inventory |
| T08 | Both versions install; only one imports | `import` failure for the broken case, later case still runs |
| T09 | Module exits zero before import completion | Nonzero overall result; no receipt for that module |
| T10 | Check only a standard-library or dependency module | Default smoke test may pass; `--require-owned` fails with context |
| T11 | Source checkout masks a missing module | Installed-wheel run fails outside the checkout |
| T12 | Deadline expires while the child is silent | Bounded termination and cleanup; next case runs |
| T13 | Child closes stdout but remains alive | Original deadline still applies; no indefinite wait |
| T14 | Verbose import and shutdown output | Capture stays within the documented budget; receipt determines completion |
| T15 | Handled interruption midway through four cases | Exit `130`; JSON reports unfinished cases; JUnit marks them skipped |
| T16 | Malformed case, duplicate label or invalid timeout | Exit `2` before creating an environment; actionable argument error |
| T17 | Report path aliases an input archive | Reject before replacement; input digest unchanged |
| T18 | One of two report writes fails after execution | Nonzero exit; surviving valid report remains readable |
| T19 | `--json -` with progress and non-ASCII text | Exactly one UTF-8 JSON document on stdout; diagnostics on stderr |
| T20 | XML control characters or repeated display labels | Parseable XML with distinct testcase identities and correct counts |
| T21 | Equal row count but a duplicate replaces a missing pair | Contract checker and Action both refuse success |
| T22 | Prior output exists; new process writes no result | No fresh report advertised; consumer fails |
| T23 | Wheel changes between planned cases | Changed bytes cannot be attributed to the original digest |
| T24 | Identical cases reordered in two reports | No regression or recovery attributed to order alone |
| T25 | Closed pipe during constraints export | Exit `2` with a concise diagnostic, not a secondary traceback |
| T26 | Historical manifest with a different platform or hash | Verification stops before replay; no fabricated compatibility verdict |
| T27 | Empty environment with only the release wheel installed | `wheelguard --help` and real baseline check work outside the repository |
| T28 | Build a wheel from the released sdist | Same public version, CLI entry point, license and supported behavior as the uploaded wheel |

### Invariants to test beyond examples

For a complete report, the following equalities apply after normalization. Generate small plans with varied row order, repeated inputs and failures in different positions. Store any failing seed and minimize it into a named regression.

```text
planned   = number of selected interpreters × number of selected cases
completed = number of result rows = passed + failed
remaining = planned - completed
failed    = sum(failures_by_stage.values())
```

Each completed pair occurs once and belongs to the plan. Counts are nonnegative integers, not booleans. Durations are finite and nonnegative. A pass requires `stage=complete`. A successful run also requires `remaining=0`, `interrupted=false`, all requested imports completed and all requested reports written successfully. A consumer must inspect the producer’s exit status as well as the report: a file alone cannot prove it is fresh.

### Compatibility and migration

- Keep existing CLI meanings for `0` (all passed), `1` (failed case or result write), `2` (usage or rejected destination) and `130` (handled interrupt). Document each companion separately. Never reinterpret an old success as a new kind of failure without a migration note and version decision.
- For 1.x, permit additive optional fields. Removing a field, changing its type, changing case identity, introducing a new mandatory input or changing a documented default needs a major-version decision. Define how consumers handle future enum values before freezing them. A reader must not turn unknown evidence into a pass.
- Keep frozen fixtures for `v0.1.0`, beta and final 1.0. Test a new reader on old reports and a pinned older reader on new reports. If that older reader rejects additive fields, fix compatibility or publish an explicit migration path before freeze.
- Announce deprecations in release notes and on stderr, never in machine-readable stdout. Keep deprecated 1.x flags through the rest of 1.x unless an exceptional correction is documented. Follow [Semantic Versioning](https://semver.org/) for the project and [Python version rules](https://packaging.python.org/en/latest/specifications/version-specifiers/) for distribution versions.

## Field trials

### 1.0.0b1 · Public beta

Recruit at least three independent downstream repositories, including one with a compiled dependency and one pure Python project. Ask maintainers to opt in. Open an integration PR only if invited. Projects owned by the same maintainer count as internal fixtures, and projects used solely as test inputs are not adopters.

Run in advisory mode first. For each pilot, record the package, public workflow permalink or consented private record, pinned SHA, expected result, time to first valid report, runtime overhead and the maintainer’s explanation of the output. Ask them to try one known bad input on a disposable branch and then restore the good version. Do not intentionally break their normal release pipeline.

| Field decision | Proposed minimum |
| --- | --- |
| Onboarding | Three independent maintainers or teams complete an initial run from published instructions. Record every intervention. |
| Repeated use | At least two repositories complete a second run on a different revision or release candidate. |
| Diagnosis | Every pilot can identify the failing case and stage from its evidence. Correct any misleading message and retest. |
| Reliability | At least 14 days of observation. No unresolved false green, unexplained false red, lost report or blocking setup defect. |
| Cost | Each pilot agrees that measured overhead fits its release workflow. Record declined adoption and reasons, not only successes. |

These are proposed project quality gates, not OpenAI program requirements. If nobody returns for a second run, pause before RC. Investigate setup cost, unclear output or overlap with existing tools. Adding features without a specific blocked use case will not answer that question.

### 1.0.0rc1 · Feature freeze

- [ ] Freeze public CLI, JSON, JUnit and Action contracts. Resolve or defer every proposed feature with a written reason. Only release blockers, test corrections and documentation fixes enter the candidate branch.
- [ ] Publish the candidate as a prerelease with exact installation and rollback instructions. Use `1.0.0rc1` in package metadata and `v1.0.0rc1` for its immutable Git tag. Keep `v0.1.0` intact.
- [ ] Run the complete promised matrix on the exact candidate SHA. Repeat on a clean runner. Exercise the Action by remote SHA, not only locally. Confirm the benchmark controls, negative cases, older-reader compatibility and install-from-sdist path.
- [ ] Have someone other than the change author follow the installation and recovery guide from a clean environment. Record whether they needed unpublished steps. If independent review is unavailable, leave the gate open.
- [ ] Observe the final candidate for at least seven calendar days. Any runtime, packaging or contract change creates a new numbered RC and restarts that window. For editorial fixes, record the reviewed diff and rerun documentation checks.

## Release procedure

### Blocking criteria and decision owners

| Severity | Examples | Required decision |
| --- | --- | --- |
| P0 | A false green, input data overwritten, incorrect artifact published, or a release that cannot be trusted | Stop promotion immediately. Release owner coordinates correction and retesting. No waiver. |
| P1 | Repeatable false red on a supported target, wrong failure stage that changes remediation, broken install, hang, lost evidence, undocumented contract break | Fix before final. Test owner supplies a regression and confirms it on the affected platform. |
| P2 | Workaround exists and the verdict remains correct, or the behavior affects only an explicitly experimental target | Record impact, workaround, owner and follow-up milestone. A maintainer must accept the deferral. |
| P3 | Editorial issue or improvement that changes no result | Schedule separately. Do not delay a release solely to clear a cosmetic backlog. |

One person may own implementation and release operations. Record the actual reviewer for acceptance, not the number of automated agents. The release owner signs the final record, the test owner supplies logs, and the pilot coordinator confirms downstream evidence. Never fill an unknown field with an assumed pass.

### Rehearsal and final build

1. **Choose the exact source.** Start from a clean checkout. Check open PRs by commit ancestry, not the UI label alone. Compare the final source to the last RC. Allow only reviewed release metadata, version and notes changes; otherwise cut another RC.
2. **Set the version once.** Use `1.0.0` in distribution metadata and `v1.0.0` for the final tag. Check module metadata, installed CLI version, changelog and release title agree. Prevent a second build from silently replacing an existing version.
3. **Build outside the development tree.** Record the Python, build frontend, backend and runner versions. Build the sdist, then build the wheel from that sdist in isolation. Inspect package contents, license, metadata and console scripts. Exclude local reports, caches, private paths and development artifacts.
4. **Test the artifacts users will receive.** Install each from local files into a fresh environment with prepared build requirements. Run from outside the checkout. Test `--help`, ownership, pass and intentional failure, JSON validation and JUnit parsing. Check the Action at the release SHA separately. A passing source checkout cannot compensate for a broken wheel.
5. **Record identity.** Generate SHA-256 values for the final wheel and sdist. Verify both before upload and again after downloading published bytes. Retain source SHA, workflow URL, manifest and build logs. If publishing attestations, verify them with the documented consumer command.
6. **Publish in stages.** Draft the GitHub release and verify attachment names and contents before making it public. Use GitHub Releases as the required distribution channel. Publish to PyPI only after verifying name control, maintainer access, recovery procedures and a successful TestPyPI rehearsal. Never advertise `pip install wheelguard` as an index install until verified on the intended index.
7. **Verify as a consumer.** From a fresh machine, follow the public README exactly. Confirm the tag resolves to the tested SHA and the GitHub release is neither draft nor prerelease. Test the published SHA-pinned Action with a separate caller. Publish the support policy, upgrade notes, known issues and recovery instructions alongside the artifacts.
8. **Promote the Action last.** Keep `v1.0.0` immutable. If offering a moving `v1` alias, document it as a convenience channel and update it only after consumer checks. Recommend full SHA pinning for release-critical jobs. Never move a versioned tag to conceal a bad build.

### Recovery drill

Before RC approval, simulate an unusable Action and a package that installs but fails to import. Record the time from detection to a working pinned fallback. Target 30 minutes to identify the affected version, post a local rehearsal notice and verify the fallback in the test consumer. No live downstream changes are required for the drill.

For a real incident, pause promotion and publish the affected versions, symptoms and tested workaround. Pin consumers to the last known-good SHA or distribution; at the first 1.0 release that may require restoring a documented 0.x configuration. If a moving Action alias exists, roll it back after confirming its destination. If PyPI was used, assess yanking the bad version under [PyPA’s yanking rules](https://packaging.python.org/en/latest/specifications/file-yanking/). Preserve historical artifacts and fixes in a new patch release. Record the root cause and add a test before reopening promotion.

### First 30 days after release

- **Day 1:** verify downloads, hashes, public examples and consumer workflow results. Triage installation and incorrect-verdict reports first.
- **Day 7:** review pilot feedback, CI failures, skipped jobs and actual runtime costs. Publish an erratum or `1.0.1` if warranted. Avoid a feature release while a correctness issue is unresolved.
- **Day 30:** publish a short maintenance review with confirmed failures, fixes and known limitations. Decide which experimental tool has enough independent use to consider for 1.1. Continue running the 1.0 fixture corpus against every 1.x change.

## Decision record

Copy this block into the candidate’s release issue. A blank evidence link means the item is still open. Keep private trial records private and link only a consented summary.

```text
Version / source SHA / last RC SHA:
Release owner / test owner / independent reviewer:
Supported interpreter × OS × architecture table:
Contract fixtures and migration guide:
T01–T28 results, including skips and reasons:
Hosted CI runs and external Action consumer:
Wheel, sdist, checksums and clean-install logs:
Historical controls / held-out results / unavailable cases:
Performance samples and approved exceptions:
Pilot repositories, second runs and observation dates:
Recovery rehearsal and tested fallback:
P0 open: __   P1 open: __   Accepted P2 items and owners:
Differences from final RC:
Decision: HOLD / SHIP   Date: __   Signed by: __
Post-publication verification links:
```

### First five issues to open

| Order | Issue title | Deliverable and closing test |
| --- | --- | --- |
| 1 | Reconcile the README with the shipped CLI and CI | Full discovery command, interruption behavior, installed scope and immutable Action example. A clean checkout can follow the guide. |
| 2 | Capture versioned report fixtures and publish schema 1 | Positive and malformed fixtures, compatibility table, structural and semantic checks. A duplicate pair cannot satisfy a missing pair. |
| 3 | Tie reports to the exact wheel under test | Record digest and producer version. Replace a fixture between cases and prove the run refuses a false green. |
| 4 | Exercise a real downstream Action consumer | Good, broken and repaired workflow runs from an independent checkout using the same test plan. |
| 5 | Make the historical comparison portable | Linux-specific manifest plus source-built offline fixtures. Report a platform mismatch separately from an import failure. |

Start with issues 1 and 2. The schema decision determines what the digest, comparison tools and downstream jobs can safely rely on.
