# Epic 8.1: chart core tests must never make live network calls
# (Bitunix or otherwise). Every fetch is faked at _get_json /
# urlopen / candles with saved responses; this guard fails loud
# if a future test reaches for the real network instead.
import socket

import pytest

_real_connect = socket.socket.connect
_real_create_connection = socket.create_connection


def _is_local(address):
    if not isinstance(address, tuple) or not address:
        return True  # AF_UNIX path or similar
    host = address[0]
    return host in ("127.0.0.1", "::1", "localhost", "")


@pytest.fixture(autouse=True)
def _no_live_network(monkeypatch):
    def guarded_connect(self, address):
        if not _is_local(address):
            raise AssertionError(
                "live network call in chart tests: connect %r; "
                "fake it with a saved response (Epic 8.1)" % (address,))
        return _real_connect(self, address)

    def guarded_create_connection(address, *args, **kwargs):
        if not _is_local(address):
            raise AssertionError(
                "live network call in chart tests: create_connection %r; "
                "fake it with a saved response (Epic 8.1)" % (address,))
        return _real_create_connection(address, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "create_connection", guarded_create_connection)
