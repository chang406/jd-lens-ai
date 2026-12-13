"""테스트 하네스 안전장치 (PRD §8, docs/PIPELINE.md §4).

1. API 키를 환경에서 지운다 → 실수로 실제 API를 부를 수 없다.
2. 외부 네트워크 소켓 연결을 막는다 → 비용·수집 0. (127.0.0.1/::1 과 유닉스 소켓만 허용)
`-m e2e` 테스트만 예외다. e2e는 사용자 승인 후에만 돈다.
"""
from __future__ import annotations

import socket

import pytest

_real_connect = socket.socket.connect


def _guarded_connect(self, address):  # type: ignore[no-untyped-def]
    host = address[0] if isinstance(address, tuple) else address
    if isinstance(host, str) and (host in ("127.0.0.1", "::1", "localhost") or host.startswith("/")):
        return _real_connect(self, address)
    raise RuntimeError(f"테스트 중 외부 네트워크 연결 차단: {address!r}")


@pytest.fixture(autouse=True)
def _offline_guard(request, monkeypatch):
    if request.node.get_closest_marker("e2e"):
        yield
        return
    for key in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "JDLENS_USE_CLI_PROFILE"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(socket.socket, "connect", _guarded_connect)
    yield
