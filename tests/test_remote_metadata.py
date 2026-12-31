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


@pytest.mark.parametrize(("suffix", "resource"), [("", "https://mcp.test/"), ("/mcp", "https://mcp.test/mcp")])
def test_login_server_is_named_exactly(client, suffix, resource):
    reply = client.get(f"/.well-known/oauth-protected-resource{suffix}")
    assert reply.status_code == 200
    assert reply.json()["authorization_servers"] == ["https://login.test"]
    assert reply.json()["resource"] == resource


@pytest.mark.parametrize("suffix", ["", "/mcp"])
def test_browser_preflight_is_answered(client, suffix):
    headers = {"Origin": "https://chat.test", "Access-Control-Request-Method": "GET"}
    reply = client.options(f"/.well-known/oauth-protected-resource{suffix}", headers=headers)
    assert reply.status_code == 200
    assert reply.headers["access-control-allow-origin"] == "*"


def test_unsigned_request_points_to_the_document(client):
    reply = client.post("/mcp", json={})
    assert reply.status_code == 401
    assert 'resource_metadata="https://mcp.test/.well-known/oauth-protected-resource"' in reply.headers["www-authenticate"]


def test_directory_token_is_served_only_when_set(client, monkeypatch):
    path = "/.well-known/openai-apps-challenge"
    assert client.get(path).status_code == 404
    monkeypatch.setenv("OPENAI_APPS_CHALLENGE", " token-123 ")
    reply = TestClient(server._build_mcp().streamable_http_app(), base_url="https://mcp.test").get(path)
    assert (reply.status_code, reply.text) == (200, "token-123")
    assert reply.headers["content-type"].startswith("text/plain")
