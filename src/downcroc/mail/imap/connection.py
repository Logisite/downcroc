from __future__ import annotations

import contextlib
import imaplib
import socket
import ssl

from imap_tools import MailBox
from imap_tools.errors import ImapToolsError, MailboxLoginError

from downcroc.domain.providers import ProviderSpec, TlsMode
from downcroc.runtime.logging.setup import EventLogger
from downcroc.runtime.net import AddressFamilyMode, connect_tcp, log_connected


class ImapAuthError(Exception):
    pass


class ImapNetworkError(Exception):
    pass


class ImapTlsError(Exception):
    pass


class ImapProtocolError(Exception):
    pass


def _race_socket(
    host: str,
    port: int,
    timeout_s: float,
    address_family: AddressFamilyMode,
    log: EventLogger | None,
) -> socket.socket:
    connected = connect_tcp(
        host,
        port,
        timeout_s=timeout_s,
        address_family=address_family,
    )
    log_connected(log, "imap", connected, host)
    return connected.sock


class _RacingPlainClient(imaplib.IMAP4):
    """Plain IMAP client whose TCP connect races resolved addresses."""

    def __init__(
        self,
        host: str,
        port: int,
        timeout: float | None,
        address_family: AddressFamilyMode,
        log: EventLogger | None,
    ) -> None:
        self._race_family = address_family
        self._race_log = log
        super().__init__(host, port, timeout=timeout)

    def _create_socket(self, timeout: float | None) -> socket.socket:
        return _race_socket(
            self.host, self.port, timeout or 0.0, self._race_family, self._race_log
        )


class _RacingSslClient(imaplib.IMAP4_SSL):
    """Implicit-TLS IMAP client: raced TCP, then wrapped with SNI."""

    def __init__(
        self,
        host: str,
        port: int,
        timeout: float | None,
        address_family: AddressFamilyMode,
        log: EventLogger | None,
    ) -> None:
        self._race_family = address_family
        self._race_log = log
        super().__init__(host, port, timeout=timeout)

    def _create_socket(self, timeout: float | None) -> socket.socket:
        sock = _race_socket(
            self.host, self.port, timeout or 0.0, self._race_family, self._race_log
        )
        return self.ssl_context.wrap_socket(sock, server_hostname=self.host)


class _PlainMailBox(MailBox):
    def __init__(
        self,
        *args: object,
        address_family: AddressFamilyMode = "auto",
        log: EventLogger | None = None,
        **kwargs: object,
    ) -> None:
        self._race_family = address_family
        self._race_log = log
        super().__init__(*args, **kwargs)

    def _get_mailbox_client(self) -> imaplib.IMAP4:
        return _RacingPlainClient(
            self._host, self._port, self._timeout, self._race_family, self._race_log
        )


class _SslMailBox(MailBox):
    def __init__(
        self,
        *args: object,
        address_family: AddressFamilyMode = "auto",
        log: EventLogger | None = None,
        **kwargs: object,
    ) -> None:
        self._race_family = address_family
        self._race_log = log
        super().__init__(*args, **kwargs)

    def _get_mailbox_client(self) -> imaplib.IMAP4:
        return _RacingSslClient(
            self._host, self._port, self._timeout, self._race_family, self._race_log
        )


class _StartTlsMailBox(MailBox):
    def __init__(
        self,
        *args: object,
        address_family: AddressFamilyMode = "auto",
        log: EventLogger | None = None,
        **kwargs: object,
    ) -> None:
        self._race_family = address_family
        self._race_log = log
        super().__init__(*args, **kwargs)

    def _get_mailbox_client(self) -> imaplib.IMAP4:
        client = _RacingPlainClient(
            self._host, self._port, self._timeout, self._race_family, self._race_log
        )
        client.starttls(ssl.create_default_context())
        return client


def authenticate(
    box: MailBox,
    address: str,
    *,
    password: str | None = None,
    access_token: str | None = None,
) -> None:
    try:
        if access_token is not None:
            box.xoauth2(address, access_token, initial_folder=None)
        else:
            box.login(address, password or "", initial_folder=None)
    except MailboxLoginError as error:
        raise ImapAuthError from error
    except imaplib.IMAP4.abort as error:
        raise ImapNetworkError from error
    except imaplib.IMAP4.error as error:
        raise ImapAuthError from error
    except ssl.SSLError as error:
        raise ImapTlsError from error
    except (OSError, TimeoutError) as error:
        raise ImapNetworkError from error
    except ImapToolsError as error:
        raise ImapNetworkError from error


def login(
    spec: ProviderSpec,
    address: str,
    *,
    password: str | None = None,
    access_token: str | None = None,
    timeout_s: float,
    address_family: AddressFamilyMode = "auto",
    log: EventLogger | None = None,
) -> None:
    box = connect(spec, timeout_s, address_family=address_family, log=log)
    try:
        authenticate(
            box,
            address,
            password=password,
            access_token=access_token,
        )
    finally:
        with contextlib.suppress(
            MailboxLoginError, imaplib.IMAP4.error, OSError, ImapToolsError
        ):
            box.logout()


def connect(
    spec: ProviderSpec,
    timeout_s: float,
    *,
    address_family: AddressFamilyMode = "auto",
    log: EventLogger | None = None,
) -> MailBox:
    try:
        if spec.imap_tls is TlsMode.SSL:
            return _SslMailBox(
                spec.imap_host,
                spec.imap_port,
                timeout=timeout_s,
                address_family=address_family,
                log=log,
            )
        if spec.imap_tls is TlsMode.STARTTLS:
            return _StartTlsMailBox(
                spec.imap_host,
                spec.imap_port,
                timeout=timeout_s,
                address_family=address_family,
                log=log,
            )
        return _PlainMailBox(
            spec.imap_host,
            spec.imap_port,
            timeout=timeout_s,
            address_family=address_family,
            log=log,
        )
    except ssl.SSLError as error:
        raise ImapTlsError from error
    except (OSError, TimeoutError) as error:
        raise ImapNetworkError from error
    except imaplib.IMAP4.error as error:
        raise ImapNetworkError from error
    except ImapToolsError as error:
        raise ImapNetworkError from error
