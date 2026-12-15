"""Length-prefixed JSON headers plus bounded-memory binary payloads."""
import json
import os
import socket
import ssl
import struct
from .integrity import CHUNK

VERSION = 1
MAX_HEADER = 65536
MAX_BODY = 1024 ** 4  # 1 TiB; disk capacity is a separate admission check.


class RemoteError(RuntimeError):
    pass


def exact(sock, count):
    chunks = bytearray()
    while len(chunks) < count:
        block = sock.recv(count - len(chunks))
        if not block:
            raise ConnectionError('Truncated frame')
        chunks.extend(block)
    return bytes(chunks)


def header(sock):
    size = struct.unpack('!I', exact(sock, 4))[0]
    if not 0 < size <= MAX_HEADER:
        raise ValueError('Invalid header length')
    value = json.loads(exact(sock, size))
    if not isinstance(value, dict) or value.get('version') != VERSION:
        raise ValueError('Unsupported protocol version')
    length = value.get('payload_length', 0)
    if type(length) is not int or not 0 <= length <= MAX_BODY:
        raise ValueError('Invalid payload length')
    return value


def send_header(sock, value):
    data = json.dumps({'version': VERSION, 'payload_length': 0, **value},
                      ensure_ascii=True).encode()
    if len(data) > MAX_HEADER:
        raise ValueError('Response too large; request a smaller page')
    sock.sendall(struct.pack('!I', len(data)) + data)


def send_file(sock, path):
    with open(path, 'rb') as source:
        while block := source.read(CHUNK):
            sock.sendall(block)


def receive_file(sock, path, size):
    with open(path, 'xb') as target:
        while size:
            block = sock.recv(min(CHUNK, size))
            if not block:
                raise ConnectionError('Incomplete file transfer')
            target.write(block)
            size -= len(block)
        target.flush()
        os.fsync(target.fileno())


def connect(config):
    sock = socket.create_connection((config['host'], int(config['port'])),
                                    timeout=config.get('timeout', 30))
    sock.settimeout(config.get('timeout', 30))
    try:
        if config.get('ca'):
            context = ssl.create_default_context(cafile=config['ca'])
            sock = context.wrap_socket(sock, server_hostname=config.get('server_name', config['host']))
        elif config['host'] not in ('127.0.0.1', 'localhost', '::1'):
            raise ValueError('Remote connections require a TLS CA certificate')
        return sock
    except Exception:
        sock.close()
        raise


def rpc(config, command, *, source=None, destination=None, **fields):
    with connect(config) as sock:
        send_header(sock, {'command': command, 'token': config['token'], **fields,
                           'payload_length': os.path.getsize(source) if source else 0})
        # Server authenticates and admits the request before accepting bytes.
        ready = header(sock)
        if not ready.get('ok'):
            raise RemoteError(ready.get('error', 'Request rejected'))
        if source:
            send_file(sock, source)
        response = header(sock)
        if not response.get('ok'):
            raise RemoteError(response.get('error', 'Operation failed'))
        if response['payload_length'] or response.get('binary'):
            if destination is None:
                raise ValueError('Download destination required')
            receive_file(sock, destination, response['payload_length'])
        return response
