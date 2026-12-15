"""Real TCP/process regression tests using only temporary synthetic files."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import socket
import struct
import sys
import tempfile
import time
import unittest
import uuid
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from distributed.client import Client
from distributed.cluster import Cluster
from distributed.hashing import HashRing
from distributed.integrity import checksum
from distributed.protocol import header, rpc, send_header, RemoteError


def free_ports():
    # Reserve a contiguous block during discovery; startup still validates binding.
    for base in range(18000, 48000, 7):
        sockets = []
        try:
            for port in range(base, base + 5):
                sock = socket.socket(); sockets.append(sock); sock.bind(('127.0.0.1', port))
            return base
        except OSError:
            pass
        finally:
            for sock in sockets: sock.close()
    raise RuntimeError('No test ports')


def wait_for(predicate, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = predicate()
        if result: return result
        time.sleep(.1)
    raise AssertionError('Condition did not become true')


class HashTests(unittest.TestCase):
    def test_deterministic_distinct_placement(self):
        ring = HashRing(['a', 'b', 'c'])
        self.assertEqual(ring.placement('file', 3), HashRing(['c', 'b', 'a']).placement('file', 3))
        self.assertEqual(3, len(set(ring.placement('file', 9))))
        self.assertEqual([], HashRing([]).placement('file', 3))

    def test_add_node_only_moves_keys_to_new_node(self):
        old, new = HashRing(['a', 'b', 'c']), HashRing(['a', 'b', 'c', 'd'])
        moved = 0
        for i in range(1000):
            a, b = old.placement(str(i), 1), new.placement(str(i), 1)
            if a != b:
                self.assertEqual(['d'], b); moved += 1
        self.assertTrue(100 < moved < 400)


class ProtocolTests(unittest.TestCase):
    def test_fragmented_header(self):
        a, b = socket.socketpair()
        try:
            body = json.dumps({'version': 1, 'payload_length': 0}).encode()
            wire = struct.pack('!I', len(body)) + body
            with ThreadPoolExecutor(1) as pool:
                future = pool.submit(header, b)
                for byte in wire: a.sendall(bytes([byte]))
                self.assertEqual(1, future.result()['version'])
        finally: a.close(); b.close()

    def test_invalid_header(self):
        a, b = socket.socketpair()
        try:
            a.sendall(struct.pack('!I', 70000))
            with self.assertRaises(ValueError): header(b)
        finally: a.close(); b.close()


class ClusterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.cluster = Cluster(cls.root / 'cluster', free_ports())
        try:
            cls.cluster.start_all()
            cls.client = Client(cls.cluster.client_config)
            wait_for(lambda: all(n['health'] == 'healthy' for n in cls.client.call('CLUSTER_STATUS')['nodes']))
        except Exception:
            cls.cluster.close(); cls.temp.cleanup(); raise

    @classmethod
    def tearDownClass(cls):
        cls.cluster.close(); cls.temp.cleanup()

    def fixture(self, content=b'synthetic payload'):
        path = self.root / (uuid.uuid4().hex + ' café.txt')
        path.write_bytes(content)
        return path

    def upload(self, path):
        response = self.client.upload(path)
        self.assertEqual('committed', response['file']['state'])
        return response['file']

    def test_upload_download_metadata_and_no_overwrite(self):
        source = self.fixture(b'content' * 200000)
        original = source.stat()
        file = self.upload(source)
        self.assertEqual(original.st_mtime_ns, file['mtime_ns'])
        target = self.root / uuid.uuid4().hex
        self.client.download(file['id'], target)
        self.assertEqual(checksum(source), checksum(target))
        self.assertEqual(original.st_mtime_ns, source.stat().st_mtime_ns)
        with self.assertRaises(FileExistsError): self.client.download(file['id'], source)
        locations = next(f for f in self.client.call('LIST_FILES')['files'] if f['id'] == file['id'])['locations']
        self.assertEqual(3, len({r['node_id'] for r in locations}))

    def test_zero_byte_file(self):
        file = self.upload(self.fixture(b''))
        target = self.root / uuid.uuid4().hex
        self.client.download(file['id'], target)
        self.assertEqual(b'', target.read_bytes())

    def test_idempotency_and_conflicting_reuse(self):
        source = self.fixture()
        op = str(uuid.uuid4())
        first = self.client.upload(source, op)
        second = self.client.upload(source, op)
        self.assertEqual(first['file']['id'], second['file']['id'])
        source.write_bytes(b'changed')
        with self.assertRaises(RemoteError): self.client.upload(source, op)

    def test_concurrent_uploads_and_downloads(self):
        sources = [self.fixture(os.urandom(100000)) for _ in range(4)]
        with ThreadPoolExecutor(4) as pool:
            files = list(pool.map(self.upload, sources))
            futures = [pool.submit(self.client.download, f['id'], self.root / (f['id'] + '.out')) for f in files]
            for future in futures: future.result()
        for source, file in zip(sources, files):
            self.assertEqual(checksum(source), checksum(self.root / (file['id'] + '.out')))

    def test_corrupt_replica_fallback_and_repair(self):
        file = self.upload(self.fixture())
        corrupt = self.cluster.root / 'node1' / 'objects' / (file['id'] + '-' + file['sha256'])
        corrupt.write_bytes(b'broken')
        self.client.download(file['id'], self.root / uuid.uuid4().hex)
        def repaired():
            try: return checksum(corrupt)[0] == file['sha256']
            except FileNotFoundError: return False
        wait_for(repaired)
        self.assertTrue(any((self.cluster.root / 'node1' / 'quarantine').iterdir()))

    def test_node_failure_pending_upload_and_restart(self):
        file = self.upload(self.fixture())
        self.cluster.stop('node1')
        try:
            wait_for(lambda: next(n for n in self.client.call('CLUSTER_STATUS')['nodes'] if n['id'] == 'node1')['health'] == 'unavailable')
            result = self.client.download(file['id'], self.root / uuid.uuid4().hex)
            self.assertNotEqual('node1', result['source_node'])
            pending = self.client.upload(self.fixture())
            self.assertEqual('pending', pending['file']['state'])
        finally:
            self.cluster.stop('coordinator')
            self.cluster.start('coordinator')
            self.cluster.start('node1')
        wait_for(lambda: self.client.call('GET_OPERATION', operation_id=pending['operation_id'])['operation']['state'] == 'complete')

    def test_coordinator_restart_preserves_metadata(self):
        file = self.upload(self.fixture())
        self.cluster.stop('coordinator'); self.cluster.start('coordinator')
        self.client.download(file['id'], self.root / uuid.uuid4().hex)
        wait_for(lambda: all(n['health'] == 'healthy' for n in self.client.call('CLUSTER_STATUS')['nodes'] if n['active']))

    def test_bad_checksum_and_incomplete_upload_not_published(self):
        source = self.fixture()
        with self.assertRaises(RemoteError):
            rpc(self.client.config, 'UPLOAD', source=source, operation_id=str(uuid.uuid4()), name='bad.txt', sha256='0'*64, size=source.stat().st_size)
        config = json.loads((self.cluster.root / 'node1.json').read_text())
        key = uuid.uuid4().hex + '-' + '0'*64
        with socket.create_connection((config['host'], config['port'])) as sock:
            send_header(sock, {'token': config['token'], 'command': 'PUT_OBJECT', 'object_id': key, 'payload_length': 100})
            self.assertTrue(header(sock)['ok']); sock.sendall(b'partial')
        time.sleep(.2)
        self.assertFalse((self.cluster.root / 'node1' / 'objects' / key).exists())

    def test_unauthenticated_request_rejected(self):
        with self.assertRaises(RemoteError): rpc({**self.client.config, 'token': 'wrong'}, 'PING')

    def test_z_membership_rebalance_and_remove(self):
        files = [self.upload(self.fixture()) for _ in range(8)]
        self.cluster.start('node4')
        node = json.loads((self.cluster.root / 'node4.json').read_text())
        self.client.call('ADD_NODE', node={k: node[k] for k in ('id', 'host', 'port')})
        ring = HashRing(['node1', 'node2', 'node3', 'node4'])
        def listed():
            result, offset = [], 0
            while offset is not None:
                page = self.client.call('LIST_FILES', offset=offset)
                result.extend(page['files']); offset = page['next_offset']
            return result
        def balanced():
            all_files = listed()
            return all({r['node_id'] for r in f['locations']} == set(ring.placement(f['id'], 3)) for f in all_files if f['state'] == 'committed')
        wait_for(balanced, 30)
        self.assertTrue(any((self.cluster.root / 'node4' / 'objects').iterdir()))
        self.client.call('REMOVE_NODE', node_id='node4')
        wait_for(lambda: all('node4' not in {r['node_id'] for r in f['locations']} for f in listed()), 30)
        for file in files: self.client.download(file['id'], self.root / uuid.uuid4().hex)
