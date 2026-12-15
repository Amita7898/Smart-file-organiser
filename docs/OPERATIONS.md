# Running, recovery, and LAN configuration

## Local operation

Use `python scripts/run_demo_cluster.py --directory /tmp/sfo-demo` or the desktop's Start local demo control. These produce editable JSON configs for a coordinator, client, and four nodes (only three start initially). Data directories and secrets are separate from the repository. Stop services before changing config values. Existing file rows retain their replication target when the coordinator default changes; there is no bulk replication-policy migration tool.

Run individual processes from the repository root:

```bash
export PYTHONPATH="$PWD/src"
python -m distributed.node --config /tmp/sfo-demo/node1.json
python -m distributed.coordinator --config /tmp/sfo-demo/coordinator.json
```

Run each in its own terminal or under your OS process supervisor; Ctrl-C stops that process. Data-directory locks are released by the OS even after a crash. Do not run a second process against the same directory. The demo manager waits for readiness and stops only the Popen children it owns, avoiding unsafe PID-file killing.

## LAN deployment

Actual multi-computer deployment was not exercised in local validation. The transport and TLS path are implemented and tested on loopback. Use a trusted LAN/firewall, certificates from your own CA, and private config/data directories. Do not expose this single-owner educational service to the public internet.

1. Create a CA and issue a server certificate for every coordinator/node hostname or IP. The certificate must include matching subject alternative names. Protect private keys; distribute only the public CA certificate to clients.
2. Copy each node config to its host, give it a unique stable `node_id`, set `host` to its LAN bind address, choose its port and a local private `data_dir`, and add `cert` and `key` absolute paths.
3. Set the same strong `token` on the nodes and the coordinator's `node_token`. Use a different strong coordinator `token` for desktop/CLI clients.
4. Set each coordinator `nodes` endpoint to the corresponding reachable LAN hostname/port, adding `ca` and optionally `server_name`. Paths in node endpoints are paths on the **coordinator host**.
5. For a remote desktop, bind the coordinator to its LAN address and supply its `cert`/`key`. The desktop client config needs its reachable `host`, port, coordinator token, and `ca` path on the **desktop host**. Optional `server_name` overrides certificate hostname matching only; it never disables it.
6. Start nodes first, then the coordinator, then open the client config in the desktop.

Example node configuration (replace every example value):

```json
{
  "node_id": "storage-a",
  "host": "192.168.1.21",
  "port": 7411,
  "data_dir": "/srv/sfo/storage-a",
  "token": "REPLACE_WITH_A_RANDOM_NODE_ROLE_SECRET",
  "cert": "/etc/sfo/storage-a.pem",
  "key": "/etc/sfo/storage-a.key",
  "timeout": 120,
  "workers": 8
}
```

Example coordinator configuration:

```json
{
  "host": "192.168.1.20",
  "port": 7410,
  "data_dir": "/srv/sfo/coordinator",
  "token": "REPLACE_WITH_A_DIFFERENT_CLIENT_ROLE_SECRET",
  "node_token": "REPLACE_WITH_A_RANDOM_NODE_ROLE_SECRET",
  "cert": "/etc/sfo/coordinator.pem",
  "key": "/etc/sfo/coordinator.key",
  "replication": 3,
  "virtual_nodes": 128,
  "heartbeat_interval": 3,
  "node_timeout": 120,
  "timeout": 120,
  "nodes": [
    {"id": "storage-a", "host": "storage-a.example.internal", "port": 7411, "ca": "/etc/sfo/ca.pem"},
    {"id": "storage-b", "host": "storage-b.example.internal", "port": 7411, "ca": "/etc/sfo/ca.pem"},
    {"id": "storage-c", "host": "storage-c.example.internal", "port": 7411, "ca": "/etc/sfo/ca.pem"}
  ]
}
```

Example desktop/CLI config:

```json
{
  "host": "coordinator.example.internal",
  "port": 7410,
  "token": "REPLACE_WITH_A_DIFFERENT_CLIENT_ROLE_SECRET",
  "ca": "/path/on/desktop/to/ca.pem",
  "timeout": 120,
  "journal": "/path/on/desktop/to/client-operations.jsonl"
}
```

Token strings must be at least 16 characters; generate strong random secrets rather than using the examples. Config-relative paths are not resolved relative to the config file: use absolute paths. Node membership persisted in SQLite takes precedence over startup config entries already known to the coordinator. Use ADD_NODE to change/re-enable an existing node endpoint; changing JSON alone does not overwrite persisted membership.

For adding a node through CLI:

```bash
python -m distributed.client --config /path/to/client.json add-node storage-d storage-d.example.internal 7411 --ca /etc/sfo/ca.pem
```

TLS certificates authenticate servers; shared role secrets authenticate requests. There is no per-user isolation, automatic secret rotation, or mutual-certificate client authorization. LAN node process start/stop belongs to the remote host supervisor; the desktop cannot remotely kill processes.

## Recovery and backups

- Failed node: restart with the same identity/data directory. Heartbeats and verification recover its status. Missing/corrupt known objects are copied from another valid replica when possible.
- Failed coordinator: restart against the same SQLite/spool directory. Pending uploads retain intent and staged bytes; completed objects are checked idempotently. Do not start a second coordinator against a copied live database.
- Lost reply: inspect the operation UUID; retry the same unchanged file with that UUID if necessary. Client demo journals preserve IDs across desktop restarts.
- Node removal: remove from placement, keep it running during drain, and watch file replica counts/events. Do not erase its directory merely because the removal request succeeded.
- Total replica loss: restore from independent backup. The application cannot reconstruct data without a good copy.
- Backup: stop coordinator and nodes for a simple consistent snapshot, then back up configs, coordinator database/WAL files and spool, and node storage to a separate failure domain. Protect secrets in backups. A live SQLite file copy alone is not a consistent backup procedure.
- Quarantine/orphan files: retained for diagnosis and possible recovery. Do not automate deletion based only on filename age. Verify metadata and independent backups before manual cleanup. Partial request directories are automatically cleaned; private orphan spool/quarantine retention is intentionally conservative.

The application stores content hashes and user filenames persistently. Event logs can contain filesystem error paths. Keep runtime directories private and redact before sharing logs. Stored file payloads are not intentionally logged.
