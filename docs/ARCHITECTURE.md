# Architecture and decisions

## Preserve the local application

`src/fileorganiser.py` still exposes the original local controls and category rules. The notebook adds three distributed tabs around that interface. `native/fileorg2.c` is unchanged. `organizer_core.py` shares one process-wide lock across wrappers because the native undo stack is global. Local actions do not call the coordinator. Progress updates avoid main-thread sleeps; automatic stop/close waits are polled through Tk. Distributed work uses four UI workers with an eight-operation admission bound and queues results for Tk's main thread.

## Process boundaries

The coordinator and each node run as independent Python processes. Source launches use `python -m distributed.node/coordinator`; frozen bundles use `--distributed-service`. Each service owns an OS-locked data directory. A node ID is persisted with its storage and cannot silently be changed. An authenticated heartbeat checks identity, preventing aliases from counting the same node twice. Distinct identities do not prove independent hardware failure domains; deployments must supply that separation.

The coordinator relays data. No direct client-node or node-node protocol is necessary in this version. That simplifies authorization and recovery at the cost of coordinator bandwidth and disk traffic.

## Object and upload lifecycle

Every upload operation has a caller-visible UUID. Its stable file ID is derived with UUID5. Object names combine file ID and SHA-256, and never contain a client-provided path. Same-name uploads produce separate immutable files. Repeating an operation ID with different filename/digest/size/mtime is rejected.

1. Client copies an opened regular file into a private temporary snapshot; detects ordinary concurrent source edits and hashes the snapshot.
2. Server receives to an exclusive temporary file, flushes it, and verifies length/digest.
3. Coordinator publishes a private spool file without replacement, then atomically inserts `files` and `operations` rows.
4. Ring placement selects distinct node IDs. Transfer workers upload to healthy targets. Each node verifies, fsyncs, and atomically hard-links the staging inode to its object name; an existing valid object is idempotent success. A corrupt existing object is quarantined before replacement.
5. SQLite records verified replicas. Once the desired replica count is satisfied, file commitment and operation completion occur in one transaction. The coordinator spool copy can then be removed.

`pending` is deliberately visible and cannot be downloaded as a committed file. If a pending upload's original client disappears, durable coordinator staging permits completion after restart. A crash before metadata intent may leave harmless orphan spool data; it is not silently served or deleted.

A committed file remains committed if replicas later become unavailable. The UI separately shows available/desired replica counts. Replica health is an observation, not a perpetual guarantee; all downloads verify bytes.

## SQLite schema (version 1)

| Table | Fields / purpose |
|---|---|
| files | id PK, name, sha256, size, mtime_ns, desired replicas, pending/committed state, created/committed times |
| nodes | id PK, endpoint JSON, active membership, observed health, last_seen, stored/free bytes, failure count |
| replicas | file_id/node_id composite PK and foreign keys, verified/unavailable state, verification time |
| operations | operation UUID PK, file FK, immutable request fingerprint, pending/complete state, error, timestamps |
| events | ordered integer ID, time, kind, optional file/node IDs, detail |

SQLite uses WAL, `synchronous=FULL`, foreign keys, a busy timeout, and a process-wide database lock around short transactions. No network calls occur inside SQL transactions. `PRAGMA user_version` rejects unsupported schemas. There is no distributed transaction: durable intent plus idempotent objects and reconciliation resolves the acknowledgement/commit gap.

## Hashing, health, and rebalancing

SHA-256 maps `node_id:virtual_index` onto a sorted ring. File IDs are hashed independently. The clockwise walk skips duplicate physical IDs; the default has 128 virtual points per node. The ring is deterministic regardless of registration order.

Heartbeats report identity and physical storage usage. First failure marks suspect; the default second consecutive failed probe marks unavailable. Timing includes network timeout and reconciliation work. A node outage does not itself remove ring membership. Healthy successor nodes may hold temporary extra replicas if spares exist.

The background cycle probes nodes, then reconciles each file. It verifies intended reachable replicas, recovers a spool copy from a healthy replica if needed, and fills missing targets. A restarted node's existing data is rediscovered by object inspection even when its acknowledgement was lost. Removed nodes stay in metadata and remain possible recovery sources until copies can safely retire.

Rebalance follows copy → verify → commit metadata → retire excess. Per-file locks serialize competing mutations. The membership lock guards a final placement recheck and retirement; a stale placement cannot retire copies against a changed membership set. Unreachable excess copies remain until the node returns. A requested removal with insufficient replacement capacity stays degraded rather than deleting necessary copies.

## Safety boundaries and recovery

No source upload is removed or modified. Downloads hash before exclusive publication and reject occupied destination names, including symlinks. Hard-link publication requires a supporting filesystem; it fails closed rather than using an overwrite-capable rename. Directories must be private to services; defending against malicious concurrent filesystem edits is not claimed.

Download tries recorded replicas and validates each result. Corruption is never returned as a successful download. Repair needs at least one good replica or intact pending spool copy. Total loss is reported, not fabricated away. Inventory is available as a paginated node command; automatic reconciliation is driven by known file IDs. Orphans are retained for operator inspection, not automatically imported into metadata.

One coordinator remains the explicit availability boundary. Replication protects against some node failures, not coordinator loss, accidental global deletion, ransomware, or total-device failure. Backup and metadata recovery procedures are separate responsibilities.
