from __future__ import annotations

import socket
import threading
import time
from unittest import mock

from downcroc.runtime.config.schema import Settings
from downcroc.runtime.net import connect_tcp


def _listener() -> tuple[socket.socket, int]:
    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen(8)
    return server, server.getsockname()[1]


def _serve(server: socket.socket, count: int) -> None:
    for _ in range(count):
        try:
            conn, _addr = server.accept()
        except OSError:
            return
        conn.close()


def test_dead_ipv6_first_falls_back_to_ipv4() -> None:
    server, port = _listener()
    try:
        thread = threading.Thread(target=_serve, args=(server, 4), daemon=True)
        thread.start()
        real = socket.getaddrinfo("127.0.0.1", port, 0, socket.SOCK_STREAM)
        dead6 = (
            socket.AF_INET6,
            socket.SOCK_STREAM,
            6,
            "",
            ("2001:db8::1", port, 0, 0),
        )
        with mock.patch(
            "downcroc.runtime.net.socket.getaddrinfo",
            return_value=[dead6, *real],
        ):
            started = time.monotonic()
            connected = connect_tcp("example.test", port, timeout_s=5.0)
            elapsed = time.monotonic() - started
        assert connected.family == socket.AF_INET
        assert connected.address == "127.0.0.1"
        assert elapsed < 2.0
        connected.sock.close()
    finally:
        server.close()


def test_silent_first_address_times_out_to_second() -> None:
    server, port = _listener()
    try:
        thread = threading.Thread(target=_serve, args=(server, 4), daemon=True)
        thread.start()
        silent6 = (
            socket.AF_INET6,
            socket.SOCK_STREAM,
            6,
            "",
            ("2001:db8::1", port, 0, 0),
        )
        real = socket.getaddrinfo("127.0.0.1", port, 0, socket.SOCK_STREAM)
        with mock.patch(
            "downcroc.runtime.net.socket.getaddrinfo",
            return_value=[silent6, *real],
        ):
            started = time.monotonic()
            connected = connect_tcp("example.test", port, timeout_s=5.0)
            elapsed = time.monotonic() - started
        assert connected.family == socket.AF_INET
        # Well under the deadline a silent first address would otherwise eat.
        assert elapsed < 2.0
        connected.sock.close()
    finally:
        server.close()


def test_refused_first_launches_next_immediately() -> None:
    server, port = _listener()
    try:
        thread = threading.Thread(target=_serve, args=(server, 4), daemon=True)
        thread.start()
        refused = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 9))
        real = socket.getaddrinfo("127.0.0.1", port, 0, socket.SOCK_STREAM)
        with mock.patch(
            "downcroc.runtime.net.socket.getaddrinfo",
            return_value=[refused, *real],
        ):
            started = time.monotonic()
            connected = connect_tcp("example.test", port, timeout_s=5.0)
            elapsed = time.monotonic() - started
        assert connected.address == "127.0.0.1"
        assert elapsed < 0.25
        connected.sock.close()
    finally:
        server.close()


def test_family_mode_filters_candidates() -> None:
    only6 = [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::1", 465, 0, 0))]
    with mock.patch("downcroc.runtime.net.socket.getaddrinfo", return_value=only6):
        try:
            connect_tcp("example.test", 465, timeout_s=2.0, address_family="ipv4")
        except OSError as error:
            assert "no ipv4 address" in str(error)
        else:  # pragma: no cover
            raise AssertionError("ipv4 mode connected to an IPv6-only resolver")
        try:
            connect_tcp("example.test", 465, timeout_s=0.1, address_family="ipv6")
        except OSError, TimeoutError:
            pass
        else:  # pragma: no cover
            raise AssertionError("ipv6 mode should have timed out")


def test_overall_deadline_bounds_the_race() -> None:
    silent = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 465))
    with mock.patch("downcroc.runtime.net.socket.getaddrinfo", return_value=[silent]):
        started = time.monotonic()
        try:
            connect_tcp("example.test", 465, timeout_s=0.6)
        except TimeoutError:
            pass
        else:  # pragma: no cover
            raise AssertionError("expected TimeoutError")
        assert time.monotonic() - started < 2.0


def test_ipv4_only_resolver_still_connects() -> None:
    server, port = _listener()
    try:
        thread = threading.Thread(target=_serve, args=(server, 2), daemon=True)
        thread.start()
        connected = connect_tcp("127.0.0.1", port, timeout_s=5.0)
        assert connected.family == socket.AF_INET
        assert connected.family_name == "ipv4"
        connected.sock.close()
    finally:
        server.close()


def test_ipv6_only_resolver_still_connects() -> None:
    try:
        server = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("::1", 0))
        server.listen(4)
    except OSError:
        return  # host has no IPv6 loopback; nothing to prove here
    port = server.getsockname()[1]
    try:
        thread = threading.Thread(target=_serve, args=(server, 2), daemon=True)
        thread.start()
        connected = connect_tcp("::1", port, timeout_s=5.0)
        assert connected.family == socket.AF_INET6
        assert connected.family_name == "ipv6"
        connected.sock.close()
    finally:
        server.close()


def test_address_family_defaults_to_auto() -> None:
    assert Settings().outbound.address_family == "auto"
    assert Settings().model_dump(mode="json")["outbound"]["address_family"] == "auto"
