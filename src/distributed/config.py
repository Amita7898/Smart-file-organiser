"""JSON configuration and an OS-released exclusive data-directory lock."""
import json
import os
from pathlib import Path


def load(path):
    config = json.loads(Path(path).read_text())
    config['data_dir'] = str(Path(config['data_dir']).expanduser().resolve())
    return config


class DataLock:
    def __init__(self, directory):
        Path(directory).mkdir(parents=True, exist_ok=True, mode=0o700)
        self.file = open(Path(directory) / '.process.lock', 'a+b')
        try:
            if os.name == 'nt':
                import msvcrt
                self.file.seek(0)
                self.file.write(b'0'); self.file.flush(); self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except Exception:
            self.file.close()
            raise

    def close(self):
        self.file.close()
