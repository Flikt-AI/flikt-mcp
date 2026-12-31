"""The sign-in document a client reads before it connects."""

from __future__ import annotations

import pytest

pytest.importorskip("mcp")
pytest.importorskip("jwt")

from starlette.testclient import TestClient

from flikt_mcp import server


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("CLERK_ISSUER", "https://login.test")
    monkeypatch.setenv("MCP_RESOURCE_URL", "https://mcp.test")
    monkeypatch.setattr(server, "_REMOTE", True)
    return TestClient(server._build_mcp().streamable_http_app(), base_url="https://mcp.test")


@pytest.mark.parametrize("suffix", ["", "/mcp"])
def test_login_server_is_named_exactly(client, suffix):
    reply = client.get(f"/.well-known/oauth-protected-resource{suffix}")
    assert reply.status_code == 200
    assert reply.json()["authorization_servers"] == ["https://login.test"]
    assert reply.json()["resource"] == "https://mcp.test/"


def test_unsigned_request_points_to_the_document(client):
    reply = client.post("/mcp", json={})
    assert reply.status_code == 401
    assert "https://mcp.test/.well-known/oauth-protected-resource" in reply.headers["www-authenticate"]
