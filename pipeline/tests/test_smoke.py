import socket

import pytest
from pytest_socket import SocketBlockedError

import pipeline


def test_package_imports() -> None:
    assert pipeline.__version__ == "0.0.0"


def test_network_is_blocked() -> None:
    with pytest.raises(SocketBlockedError):
        socket.create_connection(("example.com", 80), timeout=1)
