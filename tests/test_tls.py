"""Exercise real TLS certificates, hostname verification, and binary transport."""
import json
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from distributed.integrity import checksum
from distributed.node import Node
from distributed.protocol import rpc
from distributed.server import Server


@unittest.skipUnless(shutil.which('openssl'), 'openssl required for ephemeral test certificate')
class TLSTests(unittest.TestCase):
    def test_tls_transfer_and_hostname_rejection(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); cert, key = root / 'cert.pem', root / 'key.pem'
            subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
                            '-keyout', str(key), '-out', str(cert), '-subj', '/CN=localhost',
                            '-addext', 'subjectAltName=DNS:localhost,IP:127.0.0.1'],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            config = {'host': '127.0.0.1', 'port': 0, 'token': 'test-token-with-enough-characters',
                      'node_id': 'tls-node', 'data_dir': str(root / 'node'), 'cert': str(cert), 'key': str(key)}
            server = Server(config, Node(config))
            thread = threading.Thread(target=server.serve_forever); thread.start()
            try:
                client = {**config, 'port': server.server_address[1], 'ca': str(cert), 'server_name': 'localhost'}
                self.assertEqual('tls-node', rpc(client, 'PING')['node_id'])
                source = root / 'source'; source.write_bytes(b'synthetic TLS file' * 10000)
                object_id = uuid.uuid4().hex + '-' + checksum(source)[0]
                rpc(client, 'PUT_OBJECT', source=source, object_id=object_id)
                output = root / 'download'
                rpc(client, 'GET_OBJECT', destination=output, object_id=object_id)
                self.assertEqual(checksum(source), checksum(output))
                with self.assertRaises(OSError): rpc({**client, 'server_name': 'wrong.invalid'}, 'PING')
            finally:
                server.shutdown(); server.server_close(); thread.join()
