"""Benchmark isolated real processes using synthetic files, with JSON/Markdown output."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import time
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from distributed.client import Client
from distributed.cluster import Cluster
from distributed.integrity import checksum


def wait_for(predicate, timeout=60):
    start = time.perf_counter()
    while time.perf_counter() - start < timeout:
        if predicate(): return time.perf_counter() - start
        time.sleep(.05)
    raise TimeoutError('Benchmark cluster did not recover')


def timed(action):
    start = time.perf_counter(); result = action()
    return time.perf_counter() - start, result


def benchmark(root, factor, args):
    cluster = Cluster(root / f'rf{factor}', args.base_port, replication=factor)
    try:
        cluster.start_all()
        client = Client(cluster.client_config)
        wait_for(lambda: all(n['health'] == 'healthy' for n in client.call('CLUSTER_STATUS')['nodes']))
        source = root / f'synthetic-rf{factor}.bin'
        with source.open('wb') as output:
            for _ in range(args.size_mib): output.write(os.urandom(1024 * 1024))
        upload_times, download_times, files = [], [], []
        for i in range(args.iterations):
            elapsed, reply = timed(lambda: client.upload(source))
            if reply['file']['state'] != 'committed': raise RuntimeError('Benchmark upload did not commit')
            upload_times.append(elapsed); files.append(reply['file'])
            elapsed, _ = timed(lambda: client.download(reply['file']['id'], root / f'download-rf{factor}-{i}'))
            download_times.append(elapsed)
        with ThreadPoolExecutor(args.concurrency) as pool:
            start = time.perf_counter()
            concurrent = list(pool.map(lambda _: client.upload(source), range(args.concurrency)))
            concurrent_time = time.perf_counter() - start
        if any(reply['file']['state'] != 'committed' for reply in concurrent): raise RuntimeError('Concurrent upload incomplete')
        result = {'replication': factor, 'size_mib': args.size_mib,
                  'upload_latency_seconds': statistics.mean(upload_times),
                  'download_latency_seconds': statistics.mean(download_times),
                  'upload_mib_per_second': args.size_mib / statistics.mean(upload_times),
                  'download_mib_per_second': args.size_mib / statistics.mean(download_times),
                  'concurrent_upload_mib_per_second': args.size_mib * args.concurrency / concurrent_time,
                  'concurrent_upload_total_seconds': concurrent_time,
                  'samples_upload_seconds': upload_times, 'samples_download_seconds': download_times}
        if factor == 3:
            file = files[0]
            cluster.stop('node1')
            result['failure_detection_seconds'] = wait_for(lambda: next(n for n in client.call('CLUSTER_STATUS')['nodes'] if n['id'] == 'node1')['health'] == 'unavailable')
            result['fallback_download_seconds'], _ = timed(lambda: client.download(file['id'], root / 'fallback.bin'))
            # Remove ONE known synthetic replica in this benchmark-owned temporary cluster.
            object_path = cluster.root / 'node1' / 'objects' / (file['id'] + '-' + file['sha256'])
            object_path.unlink()
            start = time.perf_counter(); cluster.start('node1')
            def repaired():
                try: return checksum(object_path)[0] == file['sha256']
                except FileNotFoundError: return False
            wait_for(repaired)
            result['missing_replica_recovery_seconds'] = time.perf_counter() - start
            cluster.start('node4')
            node = json.loads((cluster.root / 'node4.json').read_text())
            client.call('ADD_NODE', node={k: node[k] for k in ('id', 'host', 'port')})
            from distributed.hashing import HashRing
            ring = HashRing(['node1', 'node2', 'node3', 'node4'])
            def balanced():
                listed, offset = [], 0
                while offset is not None:
                    page = client.call('LIST_FILES', offset=offset)
                    listed.extend(page['files']); offset = page['next_offset']
                return all({r['node_id'] for r in f['locations']} == set(ring.placement(f['id'], 3)) for f in listed)
            result['rebalance_seconds'] = wait_for(balanced)
        result['distribution'] = {name: {'objects': len(list((cluster.root / name / 'objects').iterdir())),
                                               'bytes': sum(p.stat().st_size for p in (cluster.root / name / 'objects').iterdir())}
                                  for name in cluster.children if name != 'coordinator'}
        return result
    finally:
        cluster.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--size-mib', type=int, default=8)
    parser.add_argument('--iterations', type=int, default=3)
    parser.add_argument('--concurrency', type=int, default=4)
    parser.add_argument('--base-port', type=int, default=17410)
    parser.add_argument('--output', type=Path, default=Path('benchmark-results'))
    args = parser.parse_args()
    if min(args.size_mib, args.iterations, args.concurrency) < 1: parser.error('sizes/counts must be positive')
    if args.concurrency > 4: parser.error('This demo benchmark supports concurrency up to 4')
    with tempfile.TemporaryDirectory(prefix='sfo-benchmark-') as directory:
        results = [benchmark(Path(directory), factor, args) for factor in (1, 3)]
    report = {'timestamp_utc': datetime.now(timezone.utc).isoformat(), 'platform': platform.platform(),
              'python': platform.python_version(), 'transport': 'loopback TCP, no TLS',
              'iterations': args.iterations, 'concurrency': args.concurrency, 'results': results,
              'replication_upload_latency_ratio': results[1]['upload_latency_seconds'] / results[0]['upload_latency_seconds']}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.with_suffix('.json').write_text(json.dumps(report, indent=2))
    lines = ['# Measured benchmark', '', f"Platform: {report['platform']}; Python {report['python']}.",
             f"UTC: {report['timestamp_utc']}. {args.iterations} sequential samples; {args.size_mib} MiB/file; {args.concurrency} concurrent uploads.",
             'All nodes share one computer and disk. Loopback TCP without TLS. These are demonstration measurements, not LAN or production capacity claims.', '',
             '| Replicas | Upload MiB/s | Download MiB/s | Upload latency s | Download latency s | Concurrent upload MiB/s |',
             '|---|---:|---:|---:|---:|---:|']
    for r in results:
        lines.append(f"| {r['replication']} | {r['upload_mib_per_second']:.2f} | {r['download_mib_per_second']:.2f} | {r['upload_latency_seconds']:.3f} | {r['download_latency_seconds']:.3f} | {r['concurrent_upload_mib_per_second']:.2f} |")
    lines.extend(['', f"RF3 / RF1 mean upload latency: {report['replication_upload_latency_ratio']:.2f}×.", '', '| Recovery measurement | Seconds |', '|---|---:|'])
    for key in ('failure_detection_seconds', 'fallback_download_seconds', 'missing_replica_recovery_seconds', 'rebalance_seconds'):
        lines.append(f"| {key.replace('_', ' ')} | {results[1][key]:.3f} |")
    lines.extend(['', 'Final physical distribution after adding node4 (includes replica copies):', '', '| Node | Objects | Bytes |', '|---|---:|---:|'])
    for node, data in results[1]['distribution'].items(): lines.append(f"| {node} | {data['objects']} | {data['bytes']} |")
    args.output.with_suffix('.md').write_text('\n'.join(lines) + '\n')
    print(json.dumps(report, indent=2))


if __name__ == '__main__': main()
