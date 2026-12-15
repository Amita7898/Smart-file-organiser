"""Adversarial regression audit: failure boundaries, safety, and configuration."""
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
from unittest.mock import patch
import uuid
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from distributed.client import Client
from distributed.cluster import Cluster
from distributed.config import DataLock
from distributed.integrity import checksum, publish
from distributed.node import Node
from distributed.protocol import header, send_header, rpc, RemoteError
from test_distributed import free_ports, wait_for


class BoundaryTests(unittest.TestCase):
    def test_invalid_protocol_versions_types_and_truncation(self):
        for value in ({'version': 2}, {'version': 1, 'payload_length': -1},
                      {'version': 1, 'payload_length': True}, {'version': 1, 'payload_length': 2**50}, []):
            with self.subTest(value=value):
                a, b = socket.socketpair()
                try:
                    data = json.dumps(value).encode(); a.sendall(struct.pack('!I', len(data)) + data)
                    with self.assertRaises(ValueError): header(b)
                finally: a.close(); b.close()
        a, b = socket.socketpair()
        try:
            a.sendall(struct.pack('!I', 10) + b'{'); a.close()
            with self.assertRaises(ConnectionError): header(b)
        finally: a.close(); b.close()

    def test_exclusive_publish_race(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); a, b, target = root / 'a', root / 'b', root / 'target'
            a.write_bytes(b'A'); b.write_bytes(b'B')
            def attempt(source):
                try: publish(source, target); return True
                except FileExistsError: return False
            with ThreadPoolExecutor(2) as pool: outcomes = list(pool.map(attempt, [a, b]))
            self.assertEqual(1, sum(outcomes)); self.assertIn(target.read_bytes(), [b'A', b'B'])
            self.assertEqual(b'A', a.read_bytes()); self.assertEqual(b'B', b.read_bytes())

    def test_download_broken_symlink_is_not_replaced(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'link'; target.symlink_to('missing')
            with self.assertRaises(FileExistsError): Client({}).download('unused', target)
            self.assertTrue(target.is_symlink())

    def test_source_modified_during_snapshot_is_rejected(self):
        import shutil
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source'; source.write_bytes(b'first')
            original = shutil.copyfileobj
            def mutate(input_file, output_file, length):
                original(input_file, output_file, length); source.write_bytes(b'changed content')
            with patch('distributed.client.shutil.copyfileobj', side_effect=mutate):
                with self.assertRaisesRegex(OSError, 'Source changed'): Client({}).upload(source)
            self.assertEqual(b'changed content', source.read_bytes())

    def test_node_identity_and_path_traversal_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            config = {'data_dir': directory, 'node_id': 'original'}; node = Node(config)
            with self.assertRaisesRegex(ValueError, 'another node'): Node({**config, 'node_id': 'different'})
            for key in ('../../outside', '/etc/passwd', 'a' * 32 + '-' + 'z' * 64):
                with self.assertRaises(ValueError): node.handle({'command': 'DELETE_OBJECT', 'object_id': key}, None, Path(directory))

    def test_disk_write_failure_keeps_existing_objects(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); node = Node({'data_dir': directory, 'node_id': 'node'})
            incoming = root / 'incoming'; incoming.write_bytes(b'new file')
            key = uuid.uuid4().hex + '-' + checksum(incoming)[0]
            existing = node.root / (uuid.uuid4().hex + '-' + checksum(incoming)[0]); existing.write_bytes(b'new file')
            with patch('distributed.node.publish', side_effect=OSError('No space left on device')):
                with self.assertRaises(OSError): node.handle({'command': 'PUT_OBJECT', 'object_id': key}, incoming, root)
            self.assertFalse((node.root / key).exists()); self.assertEqual(b'new file', existing.read_bytes())
            self.assertTrue(incoming.exists())

    @unittest.skipIf(os.name == 'nt', 'POSIX flock semantics exercised here')
    def test_duplicate_data_directory_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            first = DataLock(directory)
            try:
                with self.assertRaises(OSError): DataLock(directory)
            finally: first.close()
            second = DataLock(directory); second.close()


class ClusterAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(); cls.root = Path(cls.temp.name)
        cls.cluster = Cluster(cls.root / 'cluster', free_ports())
        try:
            cls.cluster.start_all(); cls.client = Client(cls.cluster.client_config)
            wait_for(lambda: all(n['health'] == 'healthy' for n in cls.client.call('CLUSTER_STATUS')['nodes']))
        except Exception:
            cls.cluster.close(); cls.temp.cleanup(); raise

    @classmethod
    def tearDownClass(cls): cls.cluster.close(); cls.temp.cleanup()

    def source(self):
        source = self.root / (uuid.uuid4().hex + '.txt'); source.write_bytes(os.urandom(16384)); return source

    def test_same_operation_concurrent_retries_produce_one_file(self):
        source = self.source(); operation = str(uuid.uuid4())
        with ThreadPoolExecutor(4) as pool:
            replies = list(pool.map(lambda _: self.client.upload(source, operation), range(4)))
        self.assertEqual(1, len({r['file']['id'] for r in replies}))
        self.assertTrue(all(r['file']['state'] == 'committed' for r in replies))

    def test_pending_files_not_downloadable(self):
        self.cluster.stop('node3')
        try:
            wait_for(lambda: next(n for n in self.client.call('CLUSTER_STATUS')['nodes'] if n['id'] == 'node3')['health'] == 'unavailable')
            reply = self.client.upload(self.source()); self.assertEqual('pending', reply['file']['state'])
            target = self.root / uuid.uuid4().hex
            with self.assertRaisesRegex(RemoteError, 'not committed'): self.client.download(reply['file']['id'], target)
            self.assertFalse(target.exists())
        finally: self.cluster.start('node3')
        wait_for(lambda: self.client.call('GET_OPERATION', operation_id=reply['operation_id'])['operation']['state'] == 'complete')

    def test_corrupt_coordinator_spool_recovers_from_replicas(self):
        self.cluster.stop('node3')
        try:
            wait_for(lambda: next(n for n in self.client.call('CLUSTER_STATUS')['nodes'] if n['id'] == 'node3')['health'] == 'unavailable')
            reply = self.client.upload(self.source()); self.assertEqual('pending', reply['file']['state'])
            self.cluster.stop('coordinator')
            spool = self.cluster.root / 'coordinator' / 'spool' / reply['file']['id']
            spool.write_bytes(b'corrupted staging')
        finally:
            self.cluster.start('node3'); self.cluster.start('coordinator')
        wait_for(lambda: self.client.call('GET_OPERATION', operation_id=reply['operation_id'])['operation']['state'] == 'complete')
        self.client.download(reply['file']['id'], self.root / uuid.uuid4().hex)

    def test_all_corrupt_replicas_fail_without_publishing(self):
        source = self.source(); file = self.client.upload(source)['file']; key = file['id'] + '-' + file['sha256']
        self.cluster.stop('coordinator')
        paths = [self.cluster.root / f'node{i}' / 'objects' / key for i in range(1, 4)]
        for path in paths: path.write_bytes(b'bad')
        self.cluster.start('coordinator')
        target = self.root / uuid.uuid4().hex
        try:
            with self.assertRaises(RemoteError): self.client.download(file['id'], target)
            self.assertFalse(target.exists()); self.assertEqual(file['sha256'], checksum(source)[0])
        finally:
            self.cluster.stop('coordinator')
            for path in paths: path.write_bytes(source.read_bytes())
            self.cluster.start('coordinator')
        wait_for(lambda: all(n['health'] == 'healthy' for n in self.client.call('CLUSTER_STATUS')['nodes']))

    def test_duplicate_endpoint_and_wrong_node_identity_rejected(self):
        node = json.loads((self.cluster.root / 'node1.json').read_text())
        with self.assertRaises(RemoteError): self.client.call('ADD_NODE', node={'id': 'alias', 'host': node['host'], 'port': node['port']})
        with self.assertRaises(RemoteError): self.client.call('ADD_NODE', node={'id': 'alias', 'host': 'localhost', 'port': node['port']})
        self.assertEqual(3, len(self.client.call('CLUSTER_STATUS')['nodes']))

    def test_truncated_coordinator_upload_leaves_no_operation(self):
        config = self.client.config; operation = str(uuid.uuid4())
        with socket.create_connection((config['host'], config['port'])) as sock:
            send_header(sock, {'token': config['token'], 'command': 'UPLOAD', 'operation_id': operation,
                               'name': 'partial.bin', 'sha256': '0'*64, 'size': 100, 'payload_length': 100})
            self.assertTrue(header(sock)['ok']); sock.sendall(b'partial')
        time.sleep(.1)
        with self.assertRaises(RemoteError): self.client.call('GET_OPERATION', operation_id=operation)

    def test_file_pagination_has_no_missing_or_duplicate_entries(self):
        for _ in range(23): self.client.upload(self.source())
        files, offset, pages = [], 0, 0
        while offset is not None:
            result = self.client.call('LIST_FILES', offset=offset)
            files.extend(result['files']); offset = result['next_offset']; pages += 1
        self.assertGreaterEqual(pages, 2)
        self.assertEqual(len(files), len({f['id'] for f in files}))
        self.assertGreaterEqual(len(files), 23)

    def test_unknown_commands_and_files_fail_cleanly(self):
        for command, kwargs in [('NOT_A_COMMAND', {}), ('DOWNLOAD', {'file_id': 'missing'}), ('REMOVE_NODE', {'node_id': 'missing'})]:
            with self.subTest(command=command), self.assertRaises(RemoteError): self.client.call(command, **kwargs)
        self.assertTrue(self.client.call('PING')['ok'])
