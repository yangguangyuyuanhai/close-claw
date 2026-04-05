import os
import socket

_ALLOWED = {host.strip() for host in os.environ.get("CLOSE_CLAW_ALLOWED_HOSTS", "").split(",") if host.strip()}
_ALLOWED.update(['127.0.0.1', '::1', 'localhost'])
_ORIGINAL_CREATE_CONNECTION = socket.create_connection
_ORIGINAL_CONNECT = socket.socket.connect

def _extract_host(address):
    if isinstance(address, tuple):
        return address[0]
    return address

def _guard_host(host):
    if host in _ALLOWED:
        return
    raise PermissionError(f"blocked undeclared egress to {host}")

def _guarded_create_connection(address, *args, **kwargs):
    _guard_host(_extract_host(address))
    return _ORIGINAL_CREATE_CONNECTION(address, *args, **kwargs)

def _guarded_connect(self, address):
    _guard_host(_extract_host(address))
    return _ORIGINAL_CONNECT(self, address)

socket.create_connection = _guarded_create_connection
socket.socket.connect = _guarded_connect
