"""Shared fixtures, and the guarantee that Phase 0 tests never reach a live host.

The socket guard is the load-bearing piece here. Phase 0 promises that no live
clinical API, model provider or database is contacted; a promise written in a
README is not a promise, so every non-loopback ``connect``/``connect_ex``/
``create_connection`` and every external DNS lookup raises for the whole test
session. Loopback stays open because asyncio's self-pipe and anyio's blocking
portal (which ``TestClient`` needs) bootstrap over ``127.0.0.1``; nothing in
Phase 0 listens on a port, and no Phase 0 code path is given a host to dial.

This module also pins ``APP_MODE=fixture`` and clears provider credentials from
the environment before ``app`` is imported, so a developer's real ``.env`` cannot
leak into test behavior.
"""

from __future__ import annotations

import os
import socket
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

os.environ["APP_MODE"] = "fixture"
os.environ["SESSION_BACKEND"] = "memory"
# Empty string overrides a developer .env so unit tests never open Neon/local DB.
os.environ["DATABASE_URL"] = ""
os.environ.pop("GROQ_API_KEY", None)

from app.config import Settings, reset_settings_cache  # noqa: E402
from app.service import FixtureService  # noqa: E402

FIXTURES_DIR = REPO_ROOT / "fixtures"


class LiveNetworkBlocked(RuntimeError):
    """Raised when a Phase 0 test tries to reach a host outside the loopback."""


_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def _host_of(address: object) -> str:
    if isinstance(address, (tuple, list)) and address:
        return str(address[0])
    if isinstance(address, str):
        return address
    return ""


def _guard(address: object, *, entry_point: str) -> None:
    host = _host_of(address)
    if host in _LOOPBACK:
        # asyncio's self-pipe and anyio's blocking portal bootstrap over
        # 127.0.0.1; TestClient needs them and neither touches the internet.
        return
    raise LiveNetworkBlocked(
        f"Phase 0 tests are offline by contract: {entry_point} to {host!r} is blocked. "
        "No live clinical API, model provider or database may be contacted "
        "(AGENTS.md hard boundary 5)."
    )


@pytest.fixture(scope="session", autouse=True)
def offline_contract() -> Iterator[None]:
    """Patch every socket entry point a test could plausibly reach."""
    originals = {
        "connect": socket.socket.connect,
        "connect_ex": socket.socket.connect_ex,
        "create_connection": socket.create_connection,
        "getaddrinfo": socket.getaddrinfo,
    }

    def connect(self: socket.socket, address: object) -> None:
        _guard(address, entry_point="socket.connect")
        originals["connect"](self, address)

    def connect_ex(self: socket.socket, address: object) -> int:
        _guard(address, entry_point="socket.connect_ex")
        return originals["connect_ex"](self, address)

    def create_connection(address: object, *args: object, **kwargs: object) -> socket.socket:
        _guard(address, entry_point="socket.create_connection")
        return originals["create_connection"](address, *args, **kwargs)  # type: ignore[arg-type]

    def getaddrinfo(host: object, *args: object, **kwargs: object) -> Any:
        if _host_of(host) not in _LOOPBACK:
            _guard(host, entry_point="socket.getaddrinfo (DNS)")
        return originals["getaddrinfo"](host, *args, **kwargs)  # type: ignore[arg-type]

    socket.socket.connect = connect  # type: ignore[method-assign]
    socket.socket.connect_ex = connect_ex  # type: ignore[method-assign]
    socket.create_connection = create_connection  # type: ignore[assignment]
    socket.getaddrinfo = getaddrinfo  # type: ignore[assignment]
    try:
        yield
    finally:
        socket.socket.connect = originals["connect"]  # type: ignore[method-assign]
        socket.socket.connect_ex = originals["connect_ex"]  # type: ignore[method-assign]
        socket.create_connection = originals["create_connection"]  # type: ignore[assignment]
        socket.getaddrinfo = originals["getaddrinfo"]  # type: ignore[assignment]


@pytest.fixture(scope="session")
def fixture_settings() -> Settings:
    """Settings pinned to the bundled corpus, ignoring any local ``.env`` drift."""
    return Settings(
        app_mode="fixture",
        fixtures_dir=FIXTURES_DIR,
        database_url="",
        session_backend="memory",
        _env_file=None,
    )


@pytest.fixture(autouse=True)
def isolate_settings_cache() -> Iterator[None]:
    """Keep a test that mutates env vars from leaking its Settings object into the next.

    ``get_settings`` is lru-cached process-wide, which is right for the app and
    wrong for a suite where individual tests pin their own environment.
    """
    reset_settings_cache()
    yield
    reset_settings_cache()


@pytest.fixture(scope="session")
def service(fixture_settings: Settings) -> FixtureService:
    return FixtureService(fixture_settings)


@pytest.fixture
def client(service: FixtureService) -> Iterator[object]:
    """ASGI test client over the session service.

    ``raise_server_exceptions=False`` so a contract failure surfaces as the
    unified error envelope (what a client sees) instead of a Python traceback.
    """
    from fastapi.testclient import TestClient

    from app.api import create_app

    with TestClient(create_app(service, service.settings), raise_server_exceptions=False) as ctx:
        yield ctx
