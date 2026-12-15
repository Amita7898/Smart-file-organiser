"""Independent storage-node process. Objects are immutable and checksum-addressed."""
import argparse
import logging
from pathlib import Path
import re
import shutil
import threading
import uuid
from .config import DataLock, load
from .integrity import checksum, publish, sync_dir
from .server import Server


class Node:
    def __init__(self, config):
        self.config = config
        self.root = Path(config['data_dir']) / 'objects'
        self.root.mkdir(parents=True, exist_ok=True)
        self.quarantine = self.root.parent / 'quarantine'
        self.quarantine.mkdir(exist_ok=True)
        self.locks = [threading.RLock() for _ in range(64)]
        identity = self.root.parent / 'identity'
        if identity.exists() and identity.read_text() != config['node_id']:
            raise ValueError('Storage directory belongs to another node')
        if not identity.exists():
            identity.write_text(config['node_id'])

    def handle(self, request, incoming, temporary):
        command = request['command']
        if command in ('PING', 'STATS'):
            disk = shutil.disk_usage(self.root)
            used = 0
            for entry in self.root.iterdir():
                try:
                    used += entry.stat().st_size
                except FileNotFoundError:
                    pass  # Concurrent verified retirement; next heartbeat refreshes usage.
            return {'node_id': self.config['node_id'], 'used_bytes': used,
                    'free_bytes': disk.free, 'total_bytes': disk.total}, None
        if command == 'INVENTORY':
            names = sorted(p.name for p in self.root.iterdir() if p.is_file())
            offset = max(0, int(request.get('offset', 0)))
            return {'objects': names[offset:offset + 100], 'next_offset': offset + 100 if len(names) > offset + 100 else None}, None
        key = request.get('object_id', '')
        if not re.fullmatch(r'[0-9a-f]{32}-[0-9a-f]{64}', key):
            raise ValueError('Invalid object ID')
        path = self.root / key
        with self.locks[int(key[:8], 16) % len(self.locks)]:
            if command == 'PUT_OBJECT':
                actual, size = checksum(incoming)
                if actual != key[33:]:
                    raise ValueError('Checksum mismatch')
                if path.exists():
                    existing, _ = checksum(path)
                    if existing != key[33:]:
                        path.rename(self.quarantine / (key + '-' + uuid.uuid4().hex))
                        sync_dir(self.root)
                    else:
                        return {'sha256': actual, 'size': size, 'node_id': self.config['node_id']}, None
                publish(incoming, path)
                return {'sha256': actual, 'size': size, 'node_id': self.config['node_id']}, None
            if command in ('STAT_OBJECT', 'GET_OBJECT'):
                actual, size = checksum(path)
                if actual != key[33:]:
                    raise ValueError('Corrupt object')
                if command == 'GET_OBJECT':
                    # A hard link pins this immutable version across concurrent retirement.
                    output = temporary / 'outgoing'
                    publish(path, output)
                    return {'sha256': actual, 'size': size}, output
                return {'sha256': actual, 'size': size}, None
            if command == 'DELETE_OBJECT':
                path.unlink(missing_ok=True)
                sync_dir(self.root)
                return {}, None
            raise ValueError('Unknown node command')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    args = parser.parse_args()
    config = load(args.config)
    logging.basicConfig(level=logging.INFO)
    lock = DataLock(config['data_dir'])
    try:
        with Server(config, Node(config)) as server:
            server.serve_forever()
    finally:
        lock.close()


if __name__ == '__main__':
    main()
