from __future__ import annotations

import asyncio
import logging
import socket
from unittest import mock

import pytest

from downcroc.domain.accounts import Account, AccountStatus
from downcroc.domain.policy import PolicyOverride
from downcroc.domain.providers import AuthKind, ProviderSpec, TlsMode
from downcroc.mail.gmail import api as gmail_api
from downcroc.mail.imap import connection as imap_connection
from downcroc.mail.smtp.sender import SmtpCredentials
from downcroc.mail.smtp.session import SmtpSession
from downcroc.runtime.logging.setup import EventLogger
from tests.harness.fakes import FakeMailServers
from tests.harness.gmail import FakeGmail


@pytest.fixture
def log() -> EventLogger:
    logging.basicConfig(level=logging.INFO)
    return EventLogger(logging.getLogger("test-happy-eyeballs"))


def _dead6(port: int) -> tuple:
    return (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::1", port, 0, 0))


def _poison(port: int):
    real = socket.getaddrinfo

    def fake(host, port_, family=0, type=0, proto=0, flags=0):
        results = real(host, port_, family, type, proto, flags)
        if port_ == port and type in (0, socket.SOCK_STREAM):
            return [_dead6(port), *results]
        return results

    return mock.patch("downcroc.runtime.net.socket.getaddrinfo", side_effect=fake)


def _account() -> Account:
    return Account(
        id="acct_test",
        provider="generic",
        address="alice@local.test",
        label="Alice",
        status=AccountStatus.CONNECTED,
        created_at="2026-01-01T00:00:00Z",
        last_verified_at=None,
        policy=PolicyOverride(),
        credential_key=None,
    )


def test_smtp_connect_survives_dead_ipv6_first(log) -> None:
    fakes = FakeMailServers().start()
    try:
        spec = ProviderSpec(
            id="generic",
            label="Generic",
            imap_host=fakes.host,
            imap_port=fakes.imap_port,
            imap_tls=TlsMode.NONE,
            smtp_host=fakes.host,
            smtp_port=fakes.smtp_port,
            smtp_tls=TlsMode.NONE,
            auth_kind=AuthKind.APP_PASSWORD,
            smtp_auth_mechanism="PLAIN",
            sent_folder="Sent",
            supports_idle=False,
            requires_user_agent=False,
            attachment_max_bytes=10_000_000,
            notes="",
        )
        creds = SmtpCredentials(
            address="alice@local.test",
            auth_kind=AuthKind.APP_PASSWORD,
            password="secret",
        )

        async def run() -> None:
            session = SmtpSession(
                spec, _account(), creds, timeout_s=10.0, address_family="auto", log=log
            )
            with _poison(fakes.smtp_port):
                await session.connect()
            assert session.endpoint is not None
            assert session.endpoint[0] == "ipv4"
            await session.close()

        asyncio.run(run())
    finally:
        fakes.stop()


def test_imap_connect_survives_dead_ipv6_first(log) -> None:
    fakes = FakeMailServers().start()
    try:
        spec = ProviderSpec(
            id="generic",
            label="Generic",
            imap_host=fakes.host,
            imap_port=fakes.imap_port,
            imap_tls=TlsMode.NONE,
            smtp_host=fakes.host,
            smtp_port=fakes.smtp_port,
            smtp_tls=TlsMode.NONE,
            auth_kind=AuthKind.APP_PASSWORD,
            smtp_auth_mechanism="PLAIN",
            sent_folder="Sent",
            supports_idle=False,
            requires_user_agent=False,
            attachment_max_bytes=10_000_000,
            notes="",
        )
        with _poison(fakes.imap_port):
            box = imap_connection.connect(
                spec, timeout_s=10.0, address_family="auto", log=log
            )
        try:
            imap_connection.authenticate(box, "alice@local.test", password="secret")
        finally:
            box.logout()
    finally:
        fakes.stop()


def test_gmail_profile_survives_dead_ipv6_first(log) -> None:
    gmail = FakeGmail().start()
    fakes = FakeMailServers().start()
    try:
        spec = ProviderSpec(
            id="gmail",
            label="Gmail",
            imap_host=fakes.host,
            imap_port=fakes.imap_port,
            imap_tls=TlsMode.NONE,
            smtp_host=fakes.host,
            smtp_port=fakes.smtp_port,
            smtp_tls=TlsMode.NONE,
            auth_kind=AuthKind.OAUTH2,
            smtp_auth_mechanism="XOAUTH2",
            sent_folder="Sent",
            supports_idle=False,
            requires_user_agent=False,
            attachment_max_bytes=26_214_400,
            notes="",
            transport="gmail_api",
            api_base_url=gmail.base_url,
        )
        with _poison(gmail.port):
            profile = gmail_api.profile(
                spec, "access-token", timeout_s=10.0, address_family="auto"
            )
        assert profile.address == "gmail@local.test"
    finally:
        gmail.stop()
        fakes.stop()
        gmail_api.close()
