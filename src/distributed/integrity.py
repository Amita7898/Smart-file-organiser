"""Streaming integrity and exclusive publication helpers."""
import hashlib
import os
from pathlib import Path

CHUNK = 1024 * 1024


def checksum(path):
    value = hashlib.sha256()
    size = 0
    with open(path, 'rb') as source:
        while block := source.read(CHUNK):
            value.update(block)
            size += len(block)
    return value.hexdigest(), size


def sync_dir(path):
    if os.name != 'nt':
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def publish(source, destination):
    """Atomically create a name without replacement; fail closed if unsupported."""
    os.link(source, destination)
    sync_dir(Path(destination).parent)
