"""Copy-only client with resumable operation identity and exclusive downloads."""
import argparse
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time

JOURNAL_LOCK = threading.Lock()
import uuid
from .integrity import checksum, publish
from .protocol import rpc


class Client:
    def __init__(self, config):
        self.config = config

    def call(self, command, **fields):
        return rpc(self.config, command, **fields)

    def upload(self, path, operation_id=None):
        path = Path(path)
        if path.is_symlink() or not path.is_file():
            raise ValueError('Select a regular, non-symlink file')
        operation_id = operation_id or str(uuid.uuid4())
        if self.config.get('journal'):
            with JOURNAL_LOCK:
                with open(self.config['journal'], 'a', encoding='utf-8') as journal:
                    journal.write(json.dumps({'operation_id': operation_id, 'name': path.name, 'time': time.time()}) + '\n')
                    journal.flush(); os.fsync(journal.fileno())
        with tempfile.TemporaryDirectory(prefix='sfo-upload-') as directory:
            snapshot = Path(directory) / 'snapshot'
            with path.open('rb') as source, snapshot.open('xb') as target:
                before = os.fstat(source.fileno())
                shutil.copyfileobj(source, target, 1024 * 1024)
                target.flush(); os.fsync(target.fileno())
                after = os.fstat(source.fileno())
            if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                raise OSError('Source changed during snapshot; retry when stable')
            sha, size = checksum(snapshot)
            return rpc(self.config, 'UPLOAD', source=snapshot, operation_id=operation_id,
                       name=path.name, sha256=sha, size=size, mtime_ns=before.st_mtime_ns)

    def download(self, file_id, destination):
        destination = Path(destination).absolute()
        if os.path.lexists(destination):
            raise FileExistsError('Destination already exists; no file was replaced')
        with tempfile.TemporaryDirectory(prefix='.sfo-download-', dir=destination.parent) as directory:
            stage = Path(directory) / 'download'
            response = rpc(self.config, 'DOWNLOAD', destination=stage, file_id=file_id)
            file = response['file']
            if checksum(stage) != (file['sha256'], file['size']):
                raise ValueError('Downloaded checksum mismatch')
            os.utime(stage, ns=(file['mtime_ns'], file['mtime_ns']))
            publish(stage, destination)
            return response


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True)
    sub = parser.add_subparsers(dest='command', required=True)
    upload = sub.add_parser('upload'); upload.add_argument('path'); upload.add_argument('--operation-id')
    download = sub.add_parser('download'); download.add_argument('file_id'); download.add_argument('destination')
    sub.add_parser('files'); sub.add_parser('status'); sub.add_parser('events')
    operation = sub.add_parser('operation'); operation.add_argument('operation_id')
    add = sub.add_parser('add-node'); add.add_argument('node_id'); add.add_argument('host'); add.add_argument('port', type=int); add.add_argument('--ca'); add.add_argument('--server-name')
    remove = sub.add_parser('remove-node'); remove.add_argument('node_id')
    args = parser.parse_args()
    client = Client(json.loads(Path(args.config).read_text()))
    if args.command == 'upload':
        operation_id = args.operation_id or str(uuid.uuid4())
        print('Operation ID:', operation_id, flush=True)
        result = client.upload(args.path, operation_id)
    elif args.command == 'download':
        result = client.download(args.file_id, args.destination)
    elif args.command == 'add-node':
        node = {'id': args.node_id, 'host': args.host, 'port': args.port}
        if args.ca: node['ca'] = args.ca
        if args.server_name: node['server_name'] = args.server_name
        result = client.call('ADD_NODE', node=node)
    elif args.command == 'remove-node':
        result = client.call('REMOVE_NODE', node_id=args.node_id)
    elif args.command == 'operation':
        result = client.call('GET_OPERATION', operation_id=args.operation_id)
    else:
        result = client.call({'files': 'LIST_FILES', 'status': 'CLUSTER_STATUS', 'events': 'EVENTS'}[args.command])
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
