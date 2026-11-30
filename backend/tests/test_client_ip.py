"""The user's IP behind proxies (app.core.context.client_ip), used for the "known network" risk signal."""

import pytest

from app.core.context import client_ip


@pytest.mark.parametrize(("peer", "forwarded", "hops", "expected"), [
    ("203.0.113.5", None, 0, "203.0.113.5"),  # no proxy
    ("203.0.113.5", "198.51.100.7", 0, "203.0.113.5"),  # no proxy trusted: header ignored
    ("172.18.0.4", "198.51.100.7", 1, "198.51.100.7"),  # Vite added the browser's address
    ("172.18.0.4", "6.6.6.6, 198.51.100.7", 1, "198.51.100.7"),  # browser tried to fake an address
    ("172.18.0.4", "6.6.6.6, 198.51.100.7, 172.18.0.1", 2, "198.51.100.7"),  # ngrok + Vite
    ("172.18.0.4", "::ffff:192.168.1.20", 1, "192.168.1.20"),  # IPv4 in IPv6 form (Node)
    ("172.18.0.4", "2001:db8::1", 1, "2001:db8::1"),
    ("172.18.0.4", "not-an-ip", 1, "172.18.0.4"),  # garbage: fall back to the peer
    ("172.18.0.4", "", 1, "172.18.0.4"),  # proxy expected but no header
    ("172.18.0.4", "198.51.100.7", 2, "198.51.100.7"),  # fewer entries than hops
    (None, None, 0, "0.0.0.0"),
])
def test_client_ip(peer, forwarded, hops, expected):
    assert client_ip(peer, forwarded, hops) == expected
