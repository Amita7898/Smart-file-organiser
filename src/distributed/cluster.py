"""Local demo process manager. Only stops child processes it started."""
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
import threading
from functools import wraps


def serialized(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self.lock:
            return method(self, *args, **kwargs)
    return wrapped
from .protocol import rpc


class Cluster:
    def __init__(self, directory, base_port=7410, replication=3):
        self.root = Path(directory).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = threading.RLock()
        self.children = {}
        self.logs = {}
        config_path = self.root / 'coordinator.json'
        if not config_path.exists():
            token, node_token = secrets.token_hex(32), secrets.token_hex(32)
            nodes = []
            for i in range(1, 5):
                node = {'id': f'node{i}', 'host': '127.0.0.1', 'port': base_port + i}
                nodes.append(node)
                self.write(f'node{i}.json', {**node, 'node_id': node['id'], 'token': node_token,
                                           'data_dir': str(self.root / f'node{i}'), 'timeout': 15})
            self.write('coordinator.json', {'host': '127.0.0.1', 'port': base_port,
                       'token': token, 'node_token': node_token, 'nodes': nodes[:3],
                       'data_dir': str(self.root / 'coordinator'), 'replication': replication,
                       'heartbeat_interval': 1, 'node_timeout': 2, 'timeout': 120})
            self.write('client.json', {'host': '127.0.0.1', 'port': base_port, 'token': token, 'timeout': 120, 'journal': str(self.root / 'client-operations.jsonl')})
        self.client_config = json.loads((self.root / 'client.json').read_text())

    def write(self, name, value):
        path = self.root / name
        with path.open('x') as target:
            json.dump(value, target, indent=2)
        path.chmod(0o600)

    @serialized
    def start(self, name):
        if name not in ('coordinator', 'node1', 'node2', 'node3', 'node4'):
            raise ValueError('Unknown local process')
        if name in self.children and self.children[name].poll() is None:
            return
        config = json.loads((self.root / (name + '.json')).read_text())
        try:
            rpc(config, 'PING')
        except Exception:
            pass
        else:
            raise RuntimeError(f'{name} is already running outside this manager')
        environment = os.environ.copy()
        environment['PYTHONPATH'] = str(Path(__file__).resolve().parents[1])
        if name in self.logs:
            self.logs[name].close()
        log = (self.root / (name + '.log')).open('ab')
        self.logs[name] = log
        service = 'coordinator' if name == 'coordinator' else 'node'
        command = ([sys.executable, '--distributed-service', service] if getattr(sys, 'frozen', False)
                   else [sys.executable, '-m', 'distributed.' + service])
        process = subprocess.Popen([*command, '--config', str(self.root / (name + '.json'))],
                                   env=environment, stdout=log, stderr=log)
        self.children[name] = process
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f'{name} exited; see {name}.log')
            try:
                rpc(config, 'PING')
                return
            except Exception:
                time.sleep(.05)
        self.stop(name)
        raise TimeoutError(f'{name} did not become ready')

    @serialized
    def stop(self, name):
        process = self.children.get(name)
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill(); process.wait()

    @serialized
    def start_all(self):
        for name in ('node1', 'node2', 'node3', 'coordinator'):
            self.start(name)

    @serialized
    def close(self):
        for name in list(self.children):
            self.stop(name)
        for log in self.logs.values():
            log.close()


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', default=str(Path.home() / '.smart-file-organizer' / 'demo'))
    parser.add_argument('--base-port', type=int, default=7410)
    args = parser.parse_args()
    cluster = Cluster(args.directory, args.base_port)
    try:
        cluster.start_all()
        print(f'Cluster ready. Client configuration: {cluster.root / "client.json"}')
        print('Commands: stop node1 | start node1 | add node4 | status | quit')
        while True:
            parts = input('cluster> ').strip().split()
            if not parts: continue
            if parts[0] == 'quit': break
            try:
                if parts[0] == 'status':
                    print(json.dumps(rpc(cluster.client_config, 'CLUSTER_STATUS'), indent=2))
                elif len(parts) == 2 and parts[0] in ('start', 'stop', 'add'):
                    if parts[0] == 'stop': cluster.stop(parts[1])
                    else:
                        cluster.start(parts[1])
                        if parts[0] == 'add':
                            node = json.loads((cluster.root / (parts[1] + '.json')).read_text())
                            rpc(cluster.client_config, 'ADD_NODE', node={k: node[k] for k in ('id', 'host', 'port')})
                else: print('Unknown command')
            except Exception as exc:
                print(exc)
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        cluster.close()


if __name__ == '__main__': main()
