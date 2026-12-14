"""Shared outbound TCP connecting with Happy Eyeballs address racing.

Browsers and curl do not try resolved addresses one at a time: they start
the first address, begin the next after a short stagger (~250 ms), and use
whichever connects first. Python's ``socket.create_connection`` is
sequential, so on a host whose IPv6 path is blackholed the dead first
address eats the whole deadline and IPv4 is never attempted. Every
outbound connect in downcroc (SMTP, Gmail HTTP, IMAP, OAuth HTTP) goes
through :func:`connect_tcp` here so the racing logic exists exactly once.
"""

from __future__ import annotations

import errno
import select
import socket
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

import httpcore
import httpx
from httpcore._backends.sync import SyncStream

if TYPE_CHECKING:
    from collections.abc import Iterable

    from downcroc.runtime.logging.setup import EventLogger

AddressFamilyMode = Literal["auto", "ipv4", "ipv6"]

STAGGER_S = 0.25


@dataclass(frozen=True)
class ConnectedSocket:
    """A connected TCP socket plus the endpoint that won the race."""

    sock: socket.socket
    host: str
    port: int
    family: int
    address: str
    duration_ms: int

    @property
    def family_name(self) -> str:
        return family_name(self.family)

    def log_fields(self) -> dict[str, object]:
        return {
            "family": self.family_name,
            "address": self.address,
            "port": self.port,
            "duration_ms": self.duration_ms,
        }


def family_name(family: int) -> str:
    if family == socket.AF_INET:
        return "ipv4"
    if family == socket.AF_INET6:
        return "ipv6"
    return str(family)


def _connected_quietly(sock: socket.socket) -> bool:
    """True when a non-blocking connect finished but select never fired.

    Some kernels report writability unreliably for a connect that completed
    before select was entered. ``SO_ERROR`` reads 0 both while connecting
    and once connected, but ``getpeername`` only succeeds after completion.
    """
    try:
        sock.getpeername()
    except OSError:
        return False
    return True


def _wanted(family: int, mode: AddressFamilyMode) -> bool:
    if mode == "ipv4":
        return family == socket.AF_INET
    if mode == "ipv6":
        return family == socket.AF_INET6
    return True


def _candidates(
    host: str, port: int, mode: AddressFamilyMode
) -> list[tuple[int, int, int, str]]:
    """Resolved (family, type, proto, sockaddr) tuples, filtered and deduped."""
    seen: set[tuple[int, tuple]] = set()
    found: list[tuple[int, int, int, str]] = []
    for family, socktype, proto, _canon, sockaddr in socket.getaddrinfo(
        host, port, 0, socket.SOCK_STREAM
    ):
        if not _wanted(family, mode):
            continue
        key = (family, sockaddr)
        if key in seen:
            continue
        seen.add(key)
        found.append((family, socktype, proto, sockaddr))
    return found


def connect_tcp(
    host: str,
    port: int,
    *,
    timeout_s: float | None = None,
    address_family: AddressFamilyMode = "auto",
    stagger_s: float = STAGGER_S,
    source_address: tuple[str, int] | None = None,
    socket_options: Iterable[tuple[int, int, int]] | None = None,
) -> ConnectedSocket:
    """Connect to ``host:port``, racing resolved addresses Happy-Eyeballs style.

    The first address starts immediately; each next address starts after
    ``stagger_s`` or as soon as an earlier attempt fails. The first socket
    to connect wins and the rest are closed. ``timeout_s`` is one overall
    deadline for the whole race, not a per-address budget. Raises
    ``socket.timeout`` when the deadline expires with nothing connected,
    or the last ``OSError`` when every candidate failed.
    """
    started = time.monotonic()
    deadline = None if timeout_s is None else started + max(timeout_s, 0.0)
    candidates = _candidates(host, port, address_family)
    if not candidates:
        raise OSError(
            errno.EADDRNOTAVAIL,
            f"no {address_family} address for {host}",
            host,
        )

    pending: dict[int, tuple[socket.socket, tuple[int, int, int, str]]] = {}
    errors: list[OSError] = []
    winner: ConnectedSocket | None = None
    index = 0
    next_launch = started

    def launch() -> None:
        nonlocal index, next_launch
        family, socktype, proto, sockaddr = candidates[index]
        index += 1
        sock = socket.socket(family, socktype, proto)
        try:
            if source_address is not None:
                sock.bind(source_address)
            sock.setblocking(False)
            result = sock.connect_ex(sockaddr)
        except OSError as error:
            errors.append(error)
            sock.close()
            next_launch = time.monotonic()
            return
        if result == 0:
            sock.setblocking(True)
            finish(sock, (family, socktype, proto, sockaddr))
            return
        if result not in (errno.EINPROGRESS, errno.EALREADY, errno.EWOULDBLOCK):
            errors.append(
                OSError(result, errno.errorcode.get(result, "connect failed"), sockaddr)
            )
            sock.close()
            next_launch = time.monotonic()
            return
        pending[sock.fileno()] = (sock, (family, socktype, proto, sockaddr))
        next_launch = time.monotonic() + stagger_s

    def finish(sock: socket.socket, candidate: tuple[int, int, int, str]) -> None:
        nonlocal winner
        family, _socktype, _proto, sockaddr = candidate
        winner = ConnectedSocket(
            sock=sock,
            host=host,
            port=port,
            family=family,
            address=str(sockaddr[0]),
            duration_ms=round((time.monotonic() - started) * 1000),
        )

    while winner is None:
        now = time.monotonic()
        if deadline is not None and now >= deadline:
            for sock, _candidate in pending.values():
                sock.close()
            pending.clear()
            raise TimeoutError(f"timed out connecting to {host} on port {port}")
        launched = False
        while index < len(candidates) and now >= next_launch:
            before = index
            launch()
            launched = True
            if winner is not None:
                break
            now = time.monotonic()
            if index == before:  # pragma: no cover - launch always advances
                break
            if now < next_launch:
                break
        if winner is not None:
            break
        if not pending:
            if index >= len(candidates):
                break
            wait = max(0.0, next_launch - time.monotonic())
            if deadline is not None:
                wait = min(wait, max(0.0, deadline - time.monotonic()))
            if wait > 0:
                select.select([], [], [], wait)
            continue
        wait = None
        if index < len(candidates):
            wait = max(0.0, next_launch - time.monotonic())
        if deadline is not None:
            remaining = max(0.0, deadline - time.monotonic())
            wait = remaining if wait is None else min(wait, remaining)
        # Cap the wait so quietly-completed connects (select stays silent)
        # are picked up within a poll interval instead of at the deadline.
        wait = 0.05 if wait is None else min(wait, 0.05)
        ready, _w, _x = select.select(list(pending), [], [], wait)
        # Some kernels/hosts do not report writability for a connect that
        # already completed (SO_ERROR is already 0 while select stays
        # silent), so re-check every pending socket after the wait instead
        # of trusting the ready list alone.
        for fd in list(pending):
            _sock, candidate = pending[fd]
            error_no = _sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
            if error_no == 0 and (fd in ready or _connected_quietly(_sock)):
                pending.pop(fd)
                _sock.setblocking(True)
                finish(_sock, candidate)
                break
            if fd in ready and error_no != 0:
                pending.pop(fd)
                errors.append(
                    OSError(
                        error_no,
                        errno.errorcode.get(error_no, "connect failed"),
                        candidate[3],
                    )
                )
                _sock.close()
                next_launch = min(next_launch, time.monotonic())
        _ = launched

    for sock, _candidate in pending.values():
        sock.close()
    if winner is None:
        if errors:
            raise errors[-1]
        raise OSError(errno.ECONNREFUSED, "connect failed", host)
    if socket_options:
        for option in socket_options:
            winner.sock.setsockopt(*option)
    if timeout_s is not None:
        winner.sock.settimeout(timeout_s)
    return winner


def log_connected(
    log: EventLogger | None,
    protocol: str,
    connected: ConnectedSocket,
    host: str,
) -> None:
    if log is None:
        return
    log.info(
        "network.connected",
        protocol=protocol,
        host=host,
        **connected.log_fields(),
    )


class RacingSyncBackend(httpcore.SyncBackend):
    """httpcore sync backend whose TCP connects race addresses."""

    def __init__(
        self,
        address_family: AddressFamilyMode = "auto",
        *,
        log: EventLogger | None = None,
        protocol: str | None = None,
    ) -> None:
        super().__init__()
        self._address_family = address_family
        self._log = log
        self._protocol = protocol

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[tuple[int, int, int]] | None = None,
    ) -> SyncStream:
        source = None if local_address is None else (local_address, 0)
        try:
            connected = connect_tcp(
                host,
                port,
                timeout_s=timeout,
                address_family=self._address_family,
                source_address=source,
            )
        except TimeoutError as error:
            raise httpcore.ConnectTimeout(str(error)) from error
        except OSError as error:
            raise httpcore.ConnectError(str(error)) from error
        sock = connected.sock
        for option in socket_options or []:
            sock.setsockopt(*option)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        if self._protocol is not None:
            log_connected(self._log, self._protocol, connected, host)
        return SyncStream(sock)


class RacingHTTPTransport(httpx.HTTPTransport):
    """httpx transport whose connection pool races addresses."""

    def __init__(
        self,
        *args: object,
        address_family: AddressFamilyMode = "auto",
        log: EventLogger | None = None,
        protocol: str | None = None,
        **kwargs: object,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._pool._network_backend = RacingSyncBackend(
            address_family, log=log, protocol=protocol
        )


def racing_http_client(
    address_family: AddressFamilyMode = "auto",
    *,
    log: EventLogger | None = None,
    protocol: str | None = None,
    **kwargs: object,
) -> httpx.Client:
    """httpx.Client whose new connections use :func:`connect_tcp` racing."""
    transport_kwargs: dict[str, object] = {}
    for key in (
        "verify",
        "cert",
        "trust_env",
        "http1",
        "http2",
        "limits",
        "proxy",
        "retries",
        "socket_options",
        "local_address",
        "uds",
    ):
        if key in kwargs:
            transport_kwargs[key] = kwargs.pop(key)
    kwargs.setdefault(
        "transport",
        RacingHTTPTransport(
            address_family=address_family,
            log=log,
            protocol=protocol,
            **transport_kwargs,
        ),
    )
    return httpx.Client(**kwargs)
