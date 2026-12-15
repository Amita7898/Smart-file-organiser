# Smart File Organizer 2.0

One Python/Tkinter desktop application with two capabilities: the original native-C **Local File Organizer** and genuine TCP-based **Distributed File Storage**. Storage nodes are separate operating-system processes, each with its own identity, port, and storage directory. No web frontend and no simulated cluster.

## What works

- Existing manual categorization, automatic folder scanning, drag-and-drop, no-overwrite native moves, and verified session undo.
- Copy-only uploads and verified downloads; filenames, size, modification time, and SHA-256 metadata are retained.
- A separate SQLite-backed coordinator; local organization works without it.
- SHA-256 consistent hashing with 128 virtual nodes per physical node; configurable replication (default **3**) across distinct node identities.
- Independent storage-node processes; binary streaming over versioned TCP, bounded workers, authentication, and optional TLS required for remote addresses.
- Node heartbeats, replica fallback, corruption detection/quarantine, missing-replica repair, membership changes, and copy-before-retire rebalancing.
- Durable upload operation IDs, idempotent retries, pending-operation recovery after coordinator restart, and persistent event history.
- A refreshed dark desktop with live summary cards, readable storage sizes, health-colored rows, consistent controls, and four tabs: **Local File Organizer**, **Distributed Files**, **Storage Nodes**, and **Operations**, populated from real services.
- A real-process demo manager, CLI, integration tests, and a reproducible synthetic benchmark.

Whole files are replicated as immutable objects; this version does not split files into chunks or use erasure coding. With three nodes and replication three, every node stores every file. Add a fourth node to demonstrate selective placement and rebalancing.

## Install and run

Use Python 3.14 with working Tkinter and a C compiler. The existing native engine supports macOS and Linux. Windows backend portability is a design goal, not a tested desktop feature.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python scripts/build_native.py
python src/fileorganiser.py
```

On Linux install your distribution's Tk/compiler packages first. `python -m tkinter` checks Tk availability. No new third-party backend dependencies are needed. `tkinterdnd2` supplies optional drag-and-drop.

In **Storage Nodes**, click **Start local demo**. This launches three independent nodes and a coordinator. The desktop connects automatically. Default demo files live in `~/.smart-file-organizer/demo`; ports are 7410 (coordinator), 7411–7413 (nodes), and 7414 (optional fourth node). Configs contain generated secrets; do not commit them.

The desktop stops only the processes it launched when you close it. Stored files and SQLite metadata persist. Click **Start local demo** again to restart them. Local organization does not require any service to be running.

## Interview demonstration

1. Start the desktop, select **Storage Nodes → Start local demo**, and wait for three healthy nodes.
2. In **Distributed Files**, upload a synthetic file. The source is retained. Wait for `committed` and `3 / 3` replicas.
3. Select it and click **Inspect selected** to see its ID, checksum, metadata, and replica locations.
4. Select `node1` in **Storage Nodes** and click **Stop selected**. Watch its state become unavailable and the replica count drop to `2 / 3`.
5. Download to a **new** destination. The client verifies the hash and will not replace an existing file.
6. Select `node1` and click **Start selected**. The coordinator rediscovers and verifies its objects. Missing/corrupt replicas are rebuilt when a good copy exists.
7. Click **Add local node4**. The coordinator copies objects to their new ring placements, verifies them, then retires excess replicas. Inspect locations and Operations events.
8. To demonstrate repair after actual missing data, use the benchmark: it removes one known synthetic replica from its own isolated cluster before restarting the node. Do not delete objects from a cluster containing real files.

A temporary outage does not change membership. **Remove from placement** changes membership and starts a drain; it does not forcibly discard the last usable copy. With fewer than three eligible nodes, new RF3 uploads remain `pending`; the system does not silently reduce the requirement.

## Terminal controls

Instead of starting services from the desktop, run the interactive manager in another terminal:

```bash
python scripts/run_demo_cluster.py --directory /tmp/sfo-demo --base-port 7410
```

At its prompt:

```text
stop node1
start node1
add node4
status
quit
```

`quit`/Ctrl-C stops that manager's child processes. Point the desktop at `/tmp/sfo-demo/client.json` using Browse, or launch it with:

```bash
SFO_CLIENT_CONFIG=/tmp/sfo-demo/client.json python src/fileorganiser.py
```

Do not start both managers on the same data directories/ports. The OS data-directory lock prevents competing service instances. Desktop start/stop buttons control only children launched by that desktop; use the terminal manager for its own children.

CLI examples from the repository root:

```bash
export PYTHONPATH="$PWD/src"
python -m distributed.client --config /tmp/sfo-demo/client.json upload /path/to/sample.pdf
python -m distributed.client --config /tmp/sfo-demo/client.json files
python -m distributed.client --config /tmp/sfo-demo/client.json download FILE_ID /path/to/new-copy.pdf
python -m distributed.client --config /tmp/sfo-demo/client.json status
python -m distributed.client --config /tmp/sfo-demo/client.json events
python -m distributed.client --config /tmp/sfo-demo/client.json operation OPERATION_ID
```

The upload command prints its operation ID **before** transfer. If the response is lost, query that ID. Retry the same unchanged source with `upload ... --operation-id OPERATION_ID`. Conflicting content or metadata under the same ID is rejected. Demo client operation IDs are also journaled in `client-operations.jsonl`. CLI list/events commands return one bounded page; the desktop walks file pages and incrementally fetches events.

## Architecture

```text
Tk desktop ── local Organizer wrapper ── native C organizer / undo
     │
     └── distributed client ── TCP/TLS ── coordinator ── SQLite
                                              │
                                  TCP/TLS to independent nodes
                                  ├── node1 / private objects
                                  ├── node2 / private objects
                                  └── node3 / private objects
```

Uploads are snapshotted and hashed without modifying the source. The coordinator stages received bytes on disk, records durable intent, and sends replicas using bounded transfer workers. A node validates length and SHA-256 before exclusive publication. Only acknowledged verified replicas count toward upload commitment. Downloads try replicas, verify bytes again at the client, and publish using a no-replace filesystem operation.

The coordinator has one local SQLite database and serialized short transactions. Network I/O happens outside database transactions. Per-file locks coordinate repair, upload, and downloads; membership changes are checked again before excess replicas are deleted. The existing C engine stays intact; its Python wrappers now share a process-wide lock for the C library's global undo state.

See [architecture and schema](docs/ARCHITECTURE.md), [wire protocol](docs/PROTOCOL.md), [operations and LAN setup](docs/OPERATIONS.md), and [original organizer behavior](docs/LOCAL_ORGANIZER.md).

## Project structure

```text
src/fileorganiser.py          Existing desktop, extended with tabs
src/organizer_core.py         Native C wrapper / shared lock
src/distributed/
  client.py                  Copy-only upload and exclusive download; CLI
  coordinator.py             Metadata coordination, placement, repair, membership
  node.py                    Independent immutable-object storage process
  protocol.py, server.py      Framing, streaming, auth/TLS, bounded request workers
  hashing.py, integrity.py    Consistent hashing and SHA-256/safe publication
  metadata.py, config.py      SQLite schema, configuration, process lock
  cluster.py, desktop.py     Demo process management and Tk integration
src/desktop_theme.py         Shared colors, typography, and card styling
native/fileorg2.c             Preserved native organizer
scripts/build_native.py      Existing native build
scripts/run_demo_cluster.py  Interactive real-process cluster
scripts/benchmark.py         Synthetic benchmark and readable reports
packaging/fileorganiser.spec Existing desktop bundle specification
tests/                      Native, GUI, TCP, recovery, dashboard, and TLS tests
docs/                       Architecture, operations, demo, and measurements
```

## Tests

```bash
python scripts/build_native.py
python -m unittest discover -s tests -v
GUI_TESTS=1 python -m unittest discover -s tests -v
# Linux desktop CI:
xvfb-run -a env GUI_TESTS=1 python -m unittest discover -s tests -v
```

Tests use only temporary synthetic files. The distributed suite starts real subprocesses and TCP listeners, tests concurrent transfers, corruption/fallback/repair, pending uploads, coordinator restart, membership changes, and authentication. GUI tests exercise local workflows and the distributed dashboard; TLS tests generate an ephemeral certificate using `openssl` and verify hostname rejection.

Local validation: **62 tests passed with no skips**, including the original GUI workflows and new adversarial regressions. See [validation results](docs/VALIDATION.md) for the actually executed checks and any platform limitations. CI remains configured for macOS/Linux; a local passing run is not a claim that remote CI passed.

## Benchmark

```bash
python scripts/benchmark.py --size-mib 8 --iterations 3 --concurrency 4 --output benchmark-results
```

This starts isolated real clusters with replication 1 and 3. It measures sequential throughput/latency, concurrent uploads, failure detection, fallback download, missing-replica repair, rebalancing, and physical distribution. It writes JSON and Markdown reports and cleans up its temporary processes/data. Use `--base-port` if port 17410 is occupied.

[Measured local report](docs/benchmark-local.md) and [raw JSON](docs/benchmark-local.json) are included. These short, cache-sensitive loopback measurements share one host/disk; they are not LAN capacity claims. A measured RF3/RF1 latency ratio below one is noise/cache/concurrency behavior, not evidence that replication is free.

## Build and screenshot guidance

```bash
python -m pip install -r requirements-build.txt
python scripts/build_native.py
python -m PyInstaller packaging/fileorganiser.spec
```

Frozen desktop bundles include a service entry point so the demo can spawn bundled node/coordinator processes. Build on the target OS. Ad-hoc macOS builds are not notarized releases. See validation notes for bundle checks actually performed.

Use synthetic files for screenshots. Capture: local organization, a committed file with replica locations, one unavailable node while download succeeds, and the recovery/rebalance event log. Avoid exposing tokens, personal filenames, or personal paths. The original screenshot in `docs/screenshots` depicts the earlier local organizer; it is not presented as a 2.0 screenshot.

## Known limits

- One coordinator is an availability dependency. No leader election, consensus, multi-coordinator writes, or replicated metadata service.
- Replication is **not backup**. Three processes on one laptop share its hardware failure domain. Keep independent file and metadata backups.
- Whole-file immutable versions; no deduplication, chunk resume, erasure coding, user deletion UI, or automatic original-file deletion.
- Interrupted transfers restart from byte zero. Durable pending uploads retry in the background; abandoned/orphan staging and quarantine require operator retention/cleanup policies.
- Small-cluster design: periodic reconciliation rehashes objects and scans files; coordinator disk/network and SQLite throughput bound scale. Full staging needs free space at client, coordinator, and nodes.
- Replicas balance object placement, not byte capacity. Full nodes can leave an upload pending; there is no sophisticated capacity-aware placement.
- Trusted single-owner administration. Shared role-specific secrets, TLS, and private directories; no per-user ACLs, quotas, token rotation service, or hostile-local-user sandbox.
- Preserves filename, size, mtime, and digest, not ownership, permissions, extended attributes, creation time, or directory trees. Snapshot checks detect ordinary concurrent edits but do not provide filesystem-level snapshots.
- Socket timeouts are inactivity limits, not absolute transfer deadlines. Very large/slow transfers need suitable configuration; retries are idempotent but not byte-resumable.
- Node restart and copy repair are tested locally. Actual multi-computer LAN deployment and Windows are not verified here.
- Native local moves still require supported same-filesystem exclusive rename operations. Undo remains session-only and checks inode/device identity, not historical file contents.

MIT licensed. Original provenance and third-party licensing notices remain in `docs/`.
