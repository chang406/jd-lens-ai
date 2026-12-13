"""접속 비밀번호(HTTP Basic) 미들웨어."""
from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient

from jdlens.config import Settings
from jdlens.web.app import create_app


def _auth(user: str, pw: str) -> dict[str, str]:
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()}


@pytest.fixture
def locked(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("JDLENS_ACCESS_PASSWORD", "s3cret-pw")
    monkeypatch.delenv("JDLENS_ACCESS_USER", raising=False)
    return TestClient(create_app(Settings()))


def test_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JDLENS_ACCESS_PASSWORD", raising=False)
    assert TestClient(create_app(Settings())).get("/").status_code == 200


def test_requires_credentials(locked: TestClient) -> None:
    r = locked.get("/")
    assert r.status_code == 401
    assert r.headers["www-authenticate"].startswith("Basic")
    assert locked.post("/api/analyze", json={"text": "x"}).status_code == 401


def test_wrong_password_rejected(locked: TestClient) -> None:
    assert locked.get("/", headers=_auth("jdlens", "nope")).status_code == 401
    assert locked.get("/", headers=_auth("other", "s3cret-pw")).status_code == 401
    assert locked.get("/", headers={"Authorization": "Basic !!!"}).status_code == 401


def test_right_password_passes(locked: TestClient) -> None:
    assert locked.get("/", headers=_auth("jdlens", "s3cret-pw")).status_code == 200


def test_healthz_stays_open(locked: TestClient) -> None:
    assert locked.get("/healthz").status_code == 200
