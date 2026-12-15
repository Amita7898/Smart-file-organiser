# Validation performed

Validated locally on **15 December 2026**, macOS 26.5 Apple Silicon, Python 3.14.0. Implementation is based on upstream commit `4135a52af6f1f06f2c78e731a2eefad9ffbafd99`.

## Baseline

Before changes, `python3 scripts/build_native.py` succeeded. The original suite ran 25 cases: 19 passed and six GUI cases were intentionally skipped in that headless baseline run.

## Final full suite

Dependencies were installed from the repository's pinned `requirements-build.txt` in an isolated virtual environment. Executed with `GUI_TESTS=1`:

```text
python -m unittest discover -s tests -v

Ran 62 tests in 22.250s
OK
```

**62 passed, zero skipped, zero failures.** This includes:

- 19 unchanged native safety tests: collisions, no replacement, undo identity/refusal/retry, symlinks, long paths, competing moves, Unicode, scanning.
- Six unchanged original GUI tests, including actual optional drag-and-drop behavior.
- 14 distributed tests: deterministic/distinct hashing, membership movement, fragmented/invalid framing, authenticated real-process upload/download, zero-byte files, metadata/original preservation, exclusive download, concurrent operations, idempotency conflicts, corrupt/incomplete transfer rejection, corruption fallback/repair, node outage with pending upload recovery across coordinator restart, coordinator restart with committed files, add/remove-node rebalancing, and invalid authentication.
- One actual Tk dashboard integration test: live node rows, UI-driven upload/download against real processes, and assertions that render callbacks execute on Tk's main thread.
- 15 adversarial boundary/cluster tests: malformed and truncated protocol frames, exclusive-publication races, dangling-symlink destinations, source mutation, node identity/path traversal, injected disk-write failure, duplicate process locks, concurrent same-operation retries, pending-file access, damaged coordinator staging recovery, total replica corruption, endpoint aliases, interrupted coordinator uploads, pagination, and unknown requests.
- Six GUI audit tests: compound archive categorization, trailing filename spaces, four-tab/minimum-window layout bounds, configuration error reporting, stale response rejection, and render error recovery.
- One real TLS test: ephemeral certificate, authenticated binary round-trip, and wrong-hostname rejection. The expected failed handshake emits a server SSL error log; the test succeeds by verifying rejection.

The tests use temporary synthetic files and real localhost sockets/processes, not mocked storage nodes. Test code and original C source/build scripts were retained; new tests are additive. `git diff --check` passed.

## Packaging

PyInstaller 6.20.0 built the macOS application successfully from `packaging/fileorganiser.spec`. The initial invocation was blocked by its default cache location outside the writable workspace; the successful build used an explicit writable cache and build/output directories under `/private/tmp`.

A smoke test then launched **one packaged coordinator and three packaged storage nodes** through the built executable's service entry point. A replication-three upload committed and its downloaded contents matched the synthetic source. All processes were stopped and temporary data cleaned afterward.

This verifies local bundle construction and packaged service execution. It does not establish Developer ID signing/notarization, a distributable release, or a full manual review of every bundled GUI interaction.

## Measured benchmark

Executed:

```bash
python scripts/benchmark.py --size-mib 16 --iterations 5 --output docs/benchmark-local
```

The utility ran isolated real clusters at replication factors one and three, with four concurrent uploads. Recorded RF3 results:

- Mean upload throughput: **74.95 MiB/s**; mean latency **0.2135 s**.
- Mean download throughput: **161.65 MiB/s**; mean latency **0.0990 s**.
- Concurrent upload aggregate throughput: **102.27 MiB/s**.
- Node failure detection: **3.275 s**.
- Verified fallback download: **0.095 s**.
- Missing-replica restoration after restart: **1.819 s**.
- Rebalance after adding node4: **2.042 s**.

Full samples, RF1 comparison, and final object/byte distribution are in [benchmark-local.md](benchmark-local.md) and [benchmark-local.json](benchmark-local.json). Short cached loopback measurements are noisy; RF3's slightly lower sequential latency in this sample is not a scalability claim. The recovery benchmark deliberately removes only a known synthetic replica inside its own temporary cluster.

## Not validated here

- Initial GitHub CI passed the macOS job and exposed a minimum-window Linux layout defect (the footer could be crowded out by font metrics). The layout now reserves footer space before the expanding body and uses a more compact action card; the layout assertion remains enabled. Final CI outcomes are linked from the pull request.
- Real multi-computer LAN deployment, Windows execution, or mixed-platform clusters.
- Power-loss durability, hostile-local-filesystem races, exhaustive crash injection at every instruction, long-duration stress, or production-scale capacity.
- Automatic metadata failover, chunk-resumable transfers, per-user authorization, and backups are not implemented features.

## Bug audit and interface refresh

Fixed compound `.tar.gz` categorization while preserving keyword precedence, preservation of trailing spaces in dropped filenames, stale cluster-response rendering, uncaught configuration errors in download/node controls, GUI event-pump interruption after callback errors, pending Tk callbacks during shutdown, descriptor cleanup on lock-acquisition failure, and recovery from corrupt coordinator staging. A repair polling test was made tolerant of the expected brief absence while a corrupt object is quarantined; it still requires the repaired digest to match.

The desktop now has a shared dark theme, a clearer header and tab hierarchy, local action/watched-folder cards, consistent buttons, live file/size/protection summaries, human-readable sizes, health-colored rows, a two-row node toolbar, and a scrollable severity-colored operations log. Actual Tk tests verify behavior and minimum-window layout bounds. Native screenshot capture was unavailable in this environment; no generated illustration is presented as an application screenshot.

No finite test suite establishes absence of all bugs. The explicit limits below remain applicable.
