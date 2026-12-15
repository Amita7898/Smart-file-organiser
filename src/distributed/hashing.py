"""Deterministic consistent hashing with distinct physical-node replicas."""
import bisect
import hashlib


def digest(value: str) -> int:
    return int.from_bytes(hashlib.sha256(value.encode()).digest(), 'big')


class HashRing:
    def __init__(self, nodes, virtual_nodes=128):
        if virtual_nodes < 1:
            raise ValueError('virtual_nodes must be positive')
        self.points = sorted((digest(f'{node}:{i}'), node)
                             for node in sorted(set(nodes)) for i in range(virtual_nodes))
        self.keys = [point for point, _ in self.points]

    def placement(self, key: str, replicas: int) -> list[str]:
        if replicas < 1:
            raise ValueError('replicas must be positive')
        if not self.points:
            return []
        start = bisect.bisect_left(self.keys, digest(key))
        result = []
        for offset in range(len(self.points)):
            node = self.points[(start + offset) % len(self.points)][1]
            if node not in result:
                result.append(node)
                if len(result) == replicas:
                    break
        return result
