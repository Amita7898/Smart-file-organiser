"""Single durable metadata coordinator, replica repair, and membership management."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import logging
import os
from pathlib import Path
import threading
import time
import uuid
from .config import DataLock, load
from .hashing import HashRing
from .integrity import checksum, publish, sync_dir
from .metadata import Metadata
from .protocol import rpc
from .server import Server

LOG = logging.getLogger(__name__)


class Coordinator:
    def __init__(self, config):
        self.config = config
        self.root = Path(config['data_dir'])
        self.spool = self.root / 'spool'
        self.spool.mkdir(parents=True, exist_ok=True)
        self.db = Metadata(self.root / 'metadata.sqlite3')
        self.locks = [threading.RLock() for _ in range(64)]
        self.membership = threading.RLock()
        self.stop = threading.Event()
        self.thread = None
        self.recovery_errors = {}
        self.transfers = ThreadPoolExecutor(max_workers=config.get('transfer_workers', 4))
        replicas = config.get('replication', 3)
        if type(replicas) is not int or replicas < 1:
            raise ValueError('replication must be positive')
        for node in config.get('nodes', []):
            self.add_node(node, initial=True)
        # Old verified observations must not imply that a restarted cluster is reachable.
        self.db.execute("UPDATE nodes SET health='unknown'")

    def lock_for(self, file_id):
        return self.locks[int(file_id[:8], 16) % len(self.locks)]

    def endpoint(self, node):
        return {**json.loads(node['endpoint']), 'token': self.config['node_token'],
                'timeout': self.config.get('node_timeout', 10)}

    def add_node(self, node, initial=False):
        node_id = node['id']
        if not isinstance(node_id, str) or not node_id or len(node_id) > 80:
            raise ValueError('Invalid node identity')
        endpoint = {key: node[key] for key in ('host', 'port', 'ca', 'server_name') if key in node}
        if not isinstance(endpoint.get('host'), str) or type(endpoint.get('port')) is not int or not 0 < endpoint['port'] < 65536:
            raise ValueError('Invalid node address')
        with self.membership:
            old = self.db.rows('SELECT * FROM nodes WHERE id=?', (node_id,))
            if initial and old:
                return
            peers = self.db.rows('SELECT id,endpoint FROM nodes WHERE active=1 AND id<>?', (node_id,))
            if any(json.loads(p['endpoint'])['host'] == endpoint['host'] and json.loads(p['endpoint'])['port'] == endpoint['port'] for p in peers):
                raise ValueError('Endpoint already registered under another identity')
            if not initial:
                reply = rpc({**endpoint, 'token': self.config['node_token']}, 'PING')
                if reply['node_id'] != node_id:
                    raise ValueError('Node identity mismatch')
            self.db.execute('INSERT INTO nodes(id,endpoint) VALUES(?,?) ON CONFLICT(id) DO UPDATE SET endpoint=excluded.endpoint,active=1,health=\'unknown\'',
                            (node_id, json.dumps(endpoint)))
            self.db.event('membership', 'Node registered', node_id=node_id)

    def nodes(self):
        return self.db.rows('SELECT * FROM nodes ORDER BY id')

    def file(self, file_id):
        rows = self.db.rows('SELECT * FROM files WHERE id=?', (file_id,))
        if not rows:
            raise FileNotFoundError('Unknown file ID')
        return rows[0]

    def object_id(self, file):
        return file['id'] + '-' + file['sha256']

    def health(self):
        def probe(node):
            try:
                result = rpc(self.endpoint(node), 'STATS')
                if result['node_id'] != node['id']:
                    raise ValueError('Node identity mismatch')
                self.db.execute("UPDATE nodes SET health='healthy',last_seen=?,used_bytes=?,free_bytes=?,failures=0 WHERE id=?",
                                (time.time(), result['used_bytes'], result['free_bytes'], node['id']))
                if node['health'] != 'healthy':
                    self.db.event('recovery', 'Node reachable', node_id=node['id'])
            except Exception as exc:
                failures = node['failures'] + 1
                health = 'unavailable' if failures >= self.config.get('failure_threshold', 2) else 'suspect'
                self.db.execute('UPDATE nodes SET health=?,failures=? WHERE id=?', (health, failures, node['id']))
                if node['health'] != health:
                    self.db.event('failure', str(exc), node_id=node['id'])
        list(self.transfers.map(probe, self.nodes()))

    def retrieve(self, file, output):
        candidates = self.db.rows('SELECT n.* FROM replicas r JOIN nodes n ON n.id=r.node_id WHERE r.file_id=? ORDER BY n.health=\'healthy\' DESC,r.state=\'verified\' DESC', (file['id'],))
        for node in candidates:
            output.unlink(missing_ok=True)
            try:
                rpc(self.endpoint(node), 'GET_OBJECT', destination=output, object_id=self.object_id(file))
                if checksum(output) != (file['sha256'], file['size']):
                    raise ValueError('Downloaded checksum mismatch')
                self.db.execute("UPDATE replicas SET state='verified',verified=? WHERE file_id=? AND node_id=?", (time.time(), file['id'], node['id']))
                return node['id']
            except Exception as exc:
                self.db.execute("UPDATE replicas SET state='unavailable' WHERE file_id=? AND node_id=?", (file['id'], node['id']))
                self.db.event('fallback', str(exc), file['id'], node['id'])
        output.unlink(missing_ok=True)
        raise OSError('No verified readable replica is available')

    def reconcile(self, file_id):
        with self.lock_for(file_id):
            file = self.file(file_id)
            nodes = self.nodes()
            active = [n for n in nodes if n['active']]
            ring = HashRing([n['id'] for n in active], self.config.get('virtual_nodes', 128))
            desired = ring.placement(file_id, file['replicas'])
            healthy = {n['id']: n for n in nodes if n['health'] == 'healthy'}
            # Temporary fallback placements permit repair onto spare healthy nodes.
            targets = [n for n in desired if n in healthy]
            if len(targets) < file['replicas']:
                for node in ring.placement(file_id, len(active) or 1):
                    if node in healthy and node not in targets:
                        targets.append(node)
                        if len(targets) == file['replicas']:
                            break
            verified = set()
            for node_id in targets:
                try:
                    result = rpc(self.endpoint(healthy[node_id]), 'STAT_OBJECT', object_id=self.object_id(file))
                    if (result['sha256'], result['size']) != (file['sha256'], file['size']):
                        raise ValueError('Replica metadata mismatch')
                    verified.add(node_id)
                    self.db.execute("INSERT INTO replicas VALUES(?,?,'verified',?) ON CONFLICT(file_id,node_id) DO UPDATE SET state='verified',verified=excluded.verified", (file_id, node_id, time.time()))
                except Exception:
                    self.db.execute("UPDATE replicas SET state='unavailable' WHERE file_id=? AND node_id=?", (file_id, node_id))
            source = self.spool / file_id
            if source.exists() and checksum(source) != (file['sha256'], file['size']):
                source.rename(self.spool / (file_id + '.corrupt-' + uuid.uuid4().hex))
                self.db.event('corruption', 'Damaged coordinator staging quarantined', file_id)
            if set(targets) - verified:
                if not source.exists():
                    temporary = self.spool / (file_id + '.recover')
                    try:
                        self.retrieve(file, temporary)
                        publish(temporary, source)
                    finally:
                        temporary.unlink(missing_ok=True)
                if checksum(source) != (file['sha256'], file['size']):
                    raise ValueError('Coordinator staging checksum mismatch')
                def transfer(node_id):
                    try:
                        reply = rpc(self.endpoint(healthy[node_id]), 'PUT_OBJECT', source=source, object_id=self.object_id(file))
                        if (reply['sha256'], reply['size'], reply['node_id']) != (file['sha256'], file['size'], node_id):
                            raise ValueError('Invalid storage acknowledgement')
                        self.db.execute("INSERT INTO replicas VALUES(?,?,'verified',?) ON CONFLICT(file_id,node_id) DO UPDATE SET state='verified',verified=excluded.verified", (file_id, node_id, time.time()))
                        self.db.event('replication', 'Replica verified', file_id, node_id)
                        return node_id
                    except Exception as exc:
                        self.db.event('failure', str(exc), file_id, node_id)
                        return None
                verified.update(n for n in self.transfers.map(transfer, sorted(set(targets) - verified)) if n)
            complete = len(verified) >= file['replicas']
            if complete:
                with self.db.lock, self.db.connection:
                    self.db.connection.execute("UPDATE files SET state='committed',committed=COALESCE(committed,?) WHERE id=?", (time.time(), file_id))
                    self.db.connection.execute("UPDATE operations SET state='complete',error=NULL,updated=? WHERE file_id=?", (time.time(), file_id))
                if file['state'] != 'committed':
                    self.db.event('upload', 'Upload committed', file_id)
                source.unlink(missing_ok=True)
                # Membership is held during the final check and deletion, avoiding stale retirement.
                with self.membership:
                    current = HashRing([n['id'] for n in self.nodes() if n['active']], self.config.get('virtual_nodes', 128)).placement(file_id, file['replicas'])
                    if current == desired and len(desired) == file['replicas'] and set(desired) <= verified:
                        for replica in self.db.rows('SELECT * FROM replicas WHERE file_id=?', (file_id,)):
                            node_id = replica['node_id']
                            if node_id not in desired and node_id in healthy:
                                try:
                                    rpc(self.endpoint(healthy[node_id]), 'DELETE_OBJECT', object_id=self.object_id(file))
                                    self.db.execute('DELETE FROM replicas WHERE file_id=? AND node_id=?', (file_id, node_id))
                                    self.db.event('rebalance', 'Excess replica retired after verification', file_id, node_id)
                                except Exception as exc:
                                    self.db.event('failure', str(exc), file_id, node_id)
            else:
                self.db.execute("UPDATE operations SET error='Waiting for sufficient verified replicas',updated=? WHERE file_id=? AND state<>'complete'", (time.time(), file_id))
            return complete

    def background(self):
        while not self.stop.is_set():
            try:
                self.health()
                for file in self.db.rows('SELECT id FROM files'):
                    if self.stop.is_set():
                        break
                    try:
                        complete = self.reconcile(file['id'])
                        if complete and self.recovery_errors.pop(file['id'], None):
                            self.db.event('recovery', 'Desired replica count restored', file['id'])
                        elif not complete and self.recovery_errors.get(file['id']) != 'under-replicated':
                            self.recovery_errors[file['id']] = 'under-replicated'
                            self.db.event('degraded', 'Waiting for sufficient healthy replica targets', file['id'])
                    except Exception as exc:
                        error = str(exc)
                        if self.recovery_errors.get(file['id']) != error:
                            self.recovery_errors[file['id']] = error
                            self.db.event('recovery_failure', error, file['id'])
                            LOG.warning('Repair %s: %s', file['id'], exc)
            except Exception:
                LOG.exception('Recovery cycle failed')
            self.stop.wait(self.config.get('heartbeat_interval', 3))

    def start(self):
        self.thread = threading.Thread(target=self.background, name='replica-recovery', daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join()
        self.transfers.shutdown(wait=True)
        self.db.close()

    def handle(self, request, incoming, temporary):
        command = request['command']
        if command == 'UPLOAD':
            operation_id = str(uuid.UUID(request['operation_id']))
            file_id = uuid.uuid5(uuid.NAMESPACE_URL, operation_id).hex
            name = request['name']
            if not isinstance(name, str) or not name or len(name.encode()) > 1024 or '/' in name or '\\' in name or name in ('.', '..') or '\x00' in name:
                raise ValueError('Invalid filename')
            actual, size = checksum(incoming)
            if actual != request['sha256'] or size != request['size']:
                raise ValueError('Upload checksum/length mismatch')
            mtime = request.get('mtime_ns', 0)
            if type(mtime) is not int or not 0 <= mtime <= 2**63 - 1:
                raise ValueError('Invalid timestamp')
            fingerprint = json.dumps([name, actual, size, mtime])
            with self.lock_for(file_id):
                previous = self.db.rows('SELECT * FROM operations WHERE id=?', (operation_id,))
                if previous and previous[0]['fingerprint'] != fingerprint:
                    raise ValueError('Operation ID reused for different content')
                if not previous:
                    # Durable staged bytes precede the durable intent. An orphan is harmless.
                    stage = self.spool / file_id
                    if stage.exists():
                        if checksum(stage) != (actual, size):
                            raise ValueError('Orphan staging conflict')
                    else:
                        publish(incoming, stage)
                    now = time.time()
                    with self.db.lock, self.db.connection:
                        self.db.connection.execute('INSERT INTO files VALUES(?,?,?,?,?,?,\'pending\',?,NULL)',
                                                   (file_id, name, actual, size, mtime, self.config.get('replication', 3), now))
                        self.db.connection.execute('INSERT INTO operations VALUES(?,?,?,\'pending\',NULL,?,?)', (operation_id, file_id, fingerprint, now, now))
                if self.file(file_id)['state'] != 'committed':
                    stage = self.spool / file_id
                    if stage.exists() and checksum(stage) != (actual, size):
                        stage.rename(self.spool / (file_id + '.corrupt-' + uuid.uuid4().hex))
                    if not stage.exists():
                        publish(incoming, stage)
                    try:
                        self.reconcile(file_id)
                    except Exception as exc:
                        self.db.event('failure', str(exc), file_id)
                return {'file': self.file(file_id), 'operation_id': operation_id}, None
        if command == 'DOWNLOAD':
            file = self.file(request['file_id'])
            if file['state'] != 'committed':
                raise ValueError('Upload is not committed')
            output = temporary / 'download'
            with self.lock_for(file['id']):
                node = self.retrieve(file, output)
            self.db.event('download', 'Verified download served', file['id'], node)
            return {'file': file, 'source_node': node}, output
        if command == 'LIST_FILES':
            offset = max(0, int(request.get('offset', 0)))
            files = self.db.rows('SELECT * FROM files ORDER BY created,id LIMIT 20 OFFSET ?', (offset,))
            for file in files:
                file['locations'] = self.db.rows('SELECT r.node_id,r.state,n.health FROM replicas r JOIN nodes n ON n.id=r.node_id WHERE file_id=?', (file['id'],))
                file['available_replicas'] = sum(r['state'] == 'verified' and r['health'] == 'healthy' for r in file['locations'])
            return {'files': files, 'next_offset': offset + 20 if len(files) == 20 else None}, None
        if command == 'CLUSTER_STATUS':
            nodes = self.nodes()
            for node in nodes:
                node['endpoint'] = json.loads(node['endpoint'])
            return {'nodes': nodes, 'replication': self.config.get('replication', 3)}, None
        if command == 'EVENTS':
            after = max(0, int(request.get('after', 0)))
            return {'events': self.db.rows('SELECT * FROM events WHERE id>? ORDER BY id LIMIT 50', (after,))}, None
        if command == 'GET_OPERATION':
            rows = self.db.rows('SELECT * FROM operations WHERE id=?', (request['operation_id'],))
            if not rows:
                raise FileNotFoundError('Unknown operation')
            return {'operation': rows[0]}, None
        if command == 'ADD_NODE':
            self.add_node(request['node'])
            return {}, None
        if command == 'REMOVE_NODE':
            with self.membership:
                if not any(n['id'] == request['node_id'] for n in self.nodes()):
                    raise ValueError('Unknown node')
                self.db.execute('UPDATE nodes SET active=0 WHERE id=?', (request['node_id'],))
                self.db.event('membership', 'Node removed from placement; copies retained until safe retirement', node_id=request['node_id'])
            return {}, None
        if command == 'PING':
            return {}, None
        raise ValueError('Unknown coordinator command')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    args = parser.parse_args()
    config = load(args.config)
    logging.basicConfig(level=logging.INFO)
    lock = DataLock(config['data_dir'])
    service = Coordinator(config)
    try:
        with Server(config, service) as server:
            service.start()
            server.serve_forever()
    finally:
        service.close()
        lock.close()


if __name__ == '__main__':
    main()
