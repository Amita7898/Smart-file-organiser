# TCP protocol v1

Each frame begins with a four-byte unsigned big-endian JSON-header length (1–65,536), followed by UTF-8 JSON. File frames append exactly `payload_length` raw bytes. Version must be 1; payload length must be an integer between 0 and 1 TiB. Files stream in at most 1 MiB blocks; metadata remains bounded JSON. One operation uses one connection.

Request header fields: `version`, `command`, `token`, `payload_length`, plus command-specific fields. Server authenticates and checks staging space, then responds with a zero-payload `ok: true, ready: true` admission frame. Only then does the client send file bytes. The final response has `ok: true` plus result fields and optionally `binary: true` and binary payload. Errors use `ok: false, error: string`; the connection closes after the request. An error may occur either at admission or final response.

| Command | Required fields | Result |
|---|---|---|
| UPLOAD | operation_id UUID, name, sha256, size, mtime_ns; binary bytes | file metadata and operation_id; state may be pending |
| DOWNLOAD | file_id | file metadata, source_node, verified bytes |
| LIST_FILES | optional offset | up to 20 files with replicas; next_offset |
| CLUSTER_STATUS | none | node status/usage and replication target |
| EVENTS | optional after event ID | next 50 persistent events |
| GET_OPERATION | operation_id | durable operation record |
| ADD_NODE | node: id, host, port, optional ca/server_name | success after identity validation |
| REMOVE_NODE | node_id | remove from placement; safe draining is asynchronous |
| PING | none | coordinator success or node identity/stats |
| STATS (node) | none | node_id, used_bytes, free_bytes, total_bytes |
| PUT_OBJECT (node) | object_id; binary bytes | verified digest, size, node identity |
| GET_OBJECT (node) | object_id | verified digest/size and bytes |
| STAT_OBJECT (node) | object_id | digest/size after rehash |
| INVENTORY (node) | optional offset | up to 100 object names; next_offset |
| DELETE_OBJECT (node) | object_id | idempotent retirement; coordinator only |

Object ID grammar: 32 lowercase hexadecimal file-ID characters, hyphen, 64 lowercase hexadecimal SHA-256 characters. Filenames are metadata and cannot select node paths. Corrupt existing objects are quarantined when a valid replacement arrives. Partial request directories are never included in inventory or served as objects and are cleaned after disconnect or service restart.

Default listeners have eight bounded workers; coordinator transfers use four workers. Excess connections are closed and can be retried. Socket connection/inactivity timeouts are configurable. Interrupted streams are discarded; retries restart the stream. Upload operation UUIDs and immutable object IDs make retries safe. Call GET_OPERATION after an ambiguous upload result. There is no claim of exactly-once network delivery or byte-offset resume.

Loopback may use plaintext with generated tokens. Non-loopback listeners require TLS certificates/keys; non-loopback clients require a CA path. TLS validates the certificate chain and hostname, never disables verification, and uses at least TLS 1.2 on servers. Coordinator client tokens and node-management tokens are separate secrets. All clients in each role are trusted administrators; this is not a multi-tenant authorization protocol.
