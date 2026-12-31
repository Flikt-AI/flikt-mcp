"""Flikt API client for the MCP server.

A thin, SDK-independent async HTTP layer over api.flikt.ai. Every method
maps backend errors to ``FliktApiError`` with a message safe to surface
verbatim in an agent conversation (the backend's own ``detail`` strings are
customer-facing by doctrine).

Auth: a customer-minted machine token (portal → Settings → API access),
sent as ``Authorization: Bearer flk_…``. The backend enforces scopes and
spend guards server-side; this client adds no privilege of its own.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

DEFAULT_BASE_URL = "https://api.flikt.ai"
_TIMEOUT_S = 60.0


class FliktApiError(Exception):
    """API-level failure with an agent-surfaceable message."""

    def __init__(self, status_code: int, message: str):
        self.status_code = status_code
        super().__init__(message)


def _api_detail(resp: httpx.Response) -> str | None:
    """The API's own explanation, or None when the body is not one.

    Only the API's JSON ``detail`` is written for a reader. Anything else (a
    proxy's HTML page, plain text, an unexpected shape) is never passed on.
    """
    try:
        detail = resp.json()["detail"]
    except (ValueError, KeyError, TypeError, IndexError):
        return None
    if isinstance(detail, dict):  # a coded refusal: its message is the readable part
        detail = detail.get("message")
    if isinstance(detail, list):  # request validation: one entry per problem
        detail = "; ".join(str(item["msg"]) for item in detail if isinstance(item, dict) and item.get("msg"))
    return detail if isinstance(detail, str) and detail.strip() else None


def _friendly(status_code: int, detail: str | None) -> str:
    if status_code == 401:
        return (
            "The Flikt API token was rejected (invalid, revoked, or not allowed on this "
            "operation). Check FLIKT_API_TOKEN, or mint a new token in the portal under "
            "Settings → API access."
        )
    if status_code == 402:
        # Spend guard — pass the backend's actionable message through.
        return detail or "This needs a payment or plan change. Open the project in Flikt to continue."
    if status_code == 404:
        return "Not found — check the project id (use list_projects to see what this token can access)."
    if status_code == 429:
        return "Rate limited by the Flikt API — wait a moment and retry."
    if detail:
        return f"Flikt API error ({status_code}): {detail}"
    if status_code >= 500:
        return f"Flikt is temporarily unavailable ({status_code}). Try again in a minute."
    return f"Flikt could not complete this request ({status_code})."


class FliktClient:
    def __init__(self, token: str | None = None, base_url: str | None = None):
        self._token = token or os.environ.get("FLIKT_API_TOKEN", "")
        self._base_url = (base_url or os.environ.get("FLIKT_API_BASE", DEFAULT_BASE_URL)).rstrip("/")
        if not self._token:
            raise FliktApiError(
                0,
                "FLIKT_API_TOKEN is not set. Mint a token in the Flikt portal "
                "(Settings → API access) and export it before starting the server.",
            )
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            headers={"Authorization": f"Bearer {self._token}"},
            timeout=_TIMEOUT_S,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            resp = await self._client.request(method, path, **kwargs)
        except httpx.HTTPError as e:
            # Don't echo the base URL (it can be an internal host) or raw error.
            raise FliktApiError(
                0, f"Could not reach the Flikt API ({type(e).__name__}). Check your connection and retry."
            ) from e
        if resp.status_code >= 400:
            raise FliktApiError(resp.status_code, _friendly(resp.status_code, _api_detail(resp)))
        if resp.headers.get("content-type", "").startswith("application/pdf"):
            return resp.content
        return resp.json()

    # ── Read surface (scopes: projects:read / conflicts:read / ask / rfi:read)

    async def list_projects(self) -> list[dict]:
        return await self._request("GET", "/api/projects")

    async def get_project(self, project_id: str) -> dict:
        return await self._request("GET", f"/api/projects/{project_id}")

    async def list_conflicts(
        self,
        project_id: str,
        *,
        severity: str | None = None,
        conflict_type: str | None = None,
        discipline: str | None = None,
        ball_in_court: str | None = None,
        status: str = "open",
    ) -> Any:
        params = {
            k: v
            for k, v in {
                "severity": severity,
                "conflict_type": conflict_type,
                "discipline": discipline,
                "ball_in_court": ball_in_court,
                "status": status,
            }.items()
            if v is not None
        }
        return await self._request("GET", f"/api/projects/{project_id}/conflicts", params=params)

    async def ask(self, project_id: str, question: str) -> dict:
        return await self._request("GET", f"/api/projects/{project_id}/ask", params={"q": question})

    async def download_bulk_rfis_pdf(self, project_id: str) -> bytes:
        return await self._request("GET", f"/api/projects/{project_id}/rfis.pdf")

    # ── Run rail (scope: reviews:run) ──────────────────────────────────

    async def run_review(self, project_id: str, submission_id: str) -> dict:
        return await self._request("POST", f"/api/projects/{project_id}/submissions/{submission_id}/run")
