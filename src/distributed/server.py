"""Bounded TCP workers, authenticated requests, optional TLS, private staging."""
import concurrent.futures
import hmac
import logging
import os
from pathlib import Path
import shutil
import socketserver
import ssl
import tempfile
import threading
from .protocol import header, send_header, receive_file, send_file

LOG = logging.getLogger(__name__)


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        sock = self.request
        stage = None
        try:
            sock.settimeout(self.server.config.get('timeout', 30))
            request = header(sock)
            token = request.pop('token', '')
            if not isinstance(token, str) or not hmac.compare_digest(token, self.server.config['token']):
                raise PermissionError('Authentication failed')
            size = request['payload_length']
            if size and request.get('command') not in ('UPLOAD', 'PUT_OBJECT'):
                raise ValueError('This command does not accept a payload')
            if size > shutil.disk_usage(self.server.staging).free - 1024 * 1024:
                raise OSError('Insufficient staging capacity')
            send_header(sock, {'ok': True, 'ready': True})
            with tempfile.TemporaryDirectory(dir=self.server.staging) as directory:
                stage = Path(directory) / 'incoming'
                if request.get('command') in ('UPLOAD', 'PUT_OBJECT'):
                    receive_file(sock, stage, size)
                result, output = self.server.service.handle(request, stage, Path(directory))
                send_header(sock, {'ok': True, **result, 'binary': output is not None,
                                   'payload_length': os.path.getsize(output) if output else 0})
                if output:
                    send_file(sock, output)
        except Exception as exc:
            LOG.warning('Request failed: %s', exc)
            try:
                send_header(sock, {'ok': False, 'error': str(exc)[:500]})
            except OSError:
                pass


class Server(socketserver.TCPServer):
    allow_reuse_address = True

    def __init__(self, config, service):
        self.config, self.service = config, service
        self.staging = Path(config['data_dir']) / 'requests'
        self.staging.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Exclusive process lock makes old request directories safe to discard.
        for entry in self.staging.iterdir():
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry)
        if not config.get('token') or len(config['token']) < 16:
            raise ValueError('Configure a token of at least 16 characters')
        if config['host'] not in ('127.0.0.1', 'localhost', '::1') and not config.get('cert'):
            raise ValueError('Remote listeners require TLS cert/key')
        self.context = None
        if config.get('cert'):
            self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self.context.minimum_version = ssl.TLSVersion.TLSv1_2
            self.context.load_cert_chain(config['cert'], config['key'])
        workers = config.get('workers', 8)
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
        self.slots = threading.BoundedSemaphore(workers)
        super().__init__((config['host'], config['port']), Handler)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        self.pool.submit(self.run_request, request, address)

    def run_request(self, request, address):
        try:
            if self.context:
                request.settimeout(self.config.get('timeout', 30))
                request = self.context.wrap_socket(request, server_side=True)
            self.finish_request(request, address)
        except Exception:
            LOG.exception('Connection failed')
        finally:
            self.shutdown_request(request)
            self.slots.release()

    def server_close(self):
        super().server_close()
        self.pool.shutdown(wait=True, cancel_futures=False)
