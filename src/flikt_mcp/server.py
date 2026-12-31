"""Flikt MCP server — Claude tools over the Flikt.AI customer API.

Two run modes. The hosted one leaves out ``save_rfis_pdf``:

* **Local (stdio)** — ``FLIKT_API_TOKEN=flk_… python -m flikt_mcp``. A single
  customer machine token is sent to api.flikt.ai; the backend enforces scopes
  and the 402 spend-guard. This is the developer / power-user path and what the
  PyPI package does by default.

* **Remote (hosted)** — ``FLIKT_MCP_REMOTE=1 … python -m flikt_mcp`` runs a
  multi-tenant Streamable-HTTP server (mcp.flikt.ai). Claude authenticates each
  user via Clerk OAuth (DCR); every request carries that user's Clerk OAuth JWT,
  which :mod:`flikt_mcp.auth` validates and each tool **forwards** to
  api.flikt.ai. The backend resolves the same user and applies identical tenant
  scoping — the MCP server adds no privilege of its own.

Every tool returns plain JSON-serializable data; errors surface as readable
strings (FliktApiError messages are customer-facing by doctrine).
"""

from __future__ import annotations

import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mcp.server.fastmcp import FastMCP
from mcp.types import Icon, ToolAnnotations

from flikt_mcp.client import FliktApiError, FliktClient
from flikt_mcp.fields import customer_answer, customer_findings

if TYPE_CHECKING:
    from starlette.applications import Starlette

logger = logging.getLogger("flikt_mcp.server")

_INSTRUCTIONS = (
    "Tools for Flikt.AI construction plan reviews: browse projects, read "
    "detected coordination conflicts, ask questions about results, export "
    "RFIs, and (if the token allows it) start a review of an uploaded plan "
    "set. Reviews take a while — after run_review, poll check_review_status "
    "every few minutes rather than waiting synchronously."
)

# Brand surfaced to Claude (connector UI + directory listing). This is the same
# square mark flikt.ai serves, so the connector is visually identifiable as
# Flikt everywhere it appears. Advertised in both run modes.
_WEBSITE_URL = "https://flikt.ai"
_ICONS = [
    Icon(
        src="https://flikt.ai/wp-content/uploads/2026/06/wp-site-icon-512.png",
        mimeType="image/png",
        sizes=["512x512"],
    )
]

# The API accepts questions up to this length.
_MAX_QUESTION_CHARS = 300

_REMOTE = os.environ.get("FLIKT_MCP_REMOTE", "").lower() in ("1", "true", "yes")


class _RemoteMCP(FastMCP):
    """FastMCP that names its login server exactly as that server names itself.

    The SDK turns the issuer into a URL object, which adds a trailing slash.
    Clients that compare the two names character by character then refuse to
    sign in, so this serves the same document with the issuer untouched, at
    both addresses a client may look for it.
    """

    def streamable_http_app(self) -> Starlette:
        from mcp.server.auth.routes import cors_middleware
        from starlette.requests import Request
        from starlette.responses import JSONResponse, PlainTextResponse, Response
        from starlette.routing import Route

        from flikt_mcp.auth import clerk_issuer

        app = super().streamable_http_app()
        settings = self.settings.auth
        root = str(settings.resource_server_url)
        path = self.settings.streamable_http_path

        def serve(resource: str):
            document = {
                "resource": resource,
                "authorization_servers": [clerk_issuer()],
                "scopes_supported": settings.required_scopes or [],
                "bearer_methods_supported": ["header"],
                "resource_name": "Flikt.AI",
            }

            async def metadata(request: Request) -> Response:
                return JSONResponse(document, headers={"Cache-Control": "public, max-age=3600"})

            return cors_middleware(metadata, ["GET", "OPTIONS"])

        # Each address names the resource it was built from (RFC 9728 section 3.3).
        well_known = "/.well-known/oauth-protected-resource"
        for address, resource in ((f"{well_known}{path}", root.rstrip("/") + path), (well_known, root)):
            app.router.routes.insert(0, Route(address, serve(resource), methods=["GET", "OPTIONS"]))

        # Proves to a plugin directory that this address is ours. The directory
        # shows the token at submission; it is public, not a credential.
        if token := os.environ.get("OPENAI_APPS_CHALLENGE", "").strip():

            async def challenge(request: Request) -> Response:
                return PlainTextResponse(token)

            app.router.routes.insert(0, Route("/.well-known/openai-apps-challenge", challenge, methods=["GET"]))
        return app


def _build_mcp() -> FastMCP:
    """Local mode → plain stdio FastMCP. Remote mode → Streamable-HTTP FastMCP
    wired to validate Clerk OAuth tokens and serve RFC 9728 protected-resource
    metadata."""
    if not _REMOTE:
        return FastMCP(
            "flikt",
            instructions=_INSTRUCTIONS,
            website_url=_WEBSITE_URL,
            icons=_ICONS,
        )

    from urllib.parse import urlparse

    from mcp.server.auth.settings import AuthSettings
    from mcp.server.transport_security import TransportSecuritySettings

    from flikt_mcp.auth import ClerkTokenVerifier, _audience_enforced, clerk_issuer

    if not _audience_enforced():
        logger.warning(
            "Audience binding is DISABLED (FLIKT_MCP_VERIFY_AUDIENCE off): any valid Clerk "
            "token for this instance is accepted (each still resolves to its own user via the "
            "backend's tenant scoping). Enable it once Clerk's OAuth 'aud' value is confirmed."
        )

    resource_url = os.environ.get("MCP_RESOURCE_URL", "https://mcp.flikt.ai").rstrip("/")
    host = os.environ.get("FLIKT_MCP_HOST", "0.0.0.0")
    port = int(os.environ.get("FLIKT_MCP_PORT", "8080"))
    # Empty by default to avoid locking out the first real connection before
    # Clerk's emitted scopes are confirmed (Phase 2). run_review is separately
    # gated on SCOPE_RUN below.
    required_scopes = os.environ.get("FLIKT_MCP_REQUIRED_SCOPES", "").split()
    # DNS-rebinding protection trusts only the bind host by default, so it 421s
    # ("Misdirected Request") any request whose Host header is our public domain
    # (the tunnel or mcp.flikt.ai). Allow the public resource host explicitly —
    # this keeps the protection on, just widens the allowlist to the real edge.
    public_host = urlparse(resource_url).netloc
    extra_hosts = os.environ.get("FLIKT_MCP_ALLOWED_HOSTS", "").replace(",", " ").split()
    allowed_hosts = [
        h
        for h in [
            public_host,
            "127.0.0.1",
            "localhost",
            f"127.0.0.1:{port}",
            f"localhost:{port}",
            *extra_hosts,
        ]
        if h
    ]
    transport_security = TransportSecuritySettings(
        allowed_hosts=allowed_hosts,
        allowed_origins=[resource_url, f"http://127.0.0.1:{port}", f"http://localhost:{port}"],
    )
    return _RemoteMCP(
        "flikt",
        instructions=_INSTRUCTIONS,
        website_url=_WEBSITE_URL,
        icons=_ICONS,
        token_verifier=ClerkTokenVerifier(),
        auth=AuthSettings(
            issuer_url=clerk_issuer(),
            resource_server_url=resource_url,
            required_scopes=required_scopes,
        ),
        transport_security=transport_security,
        host=host,
        port=port,
    )


mcp = _build_mcp()

_client: FliktClient | None = None


def _get_client() -> FliktClient:
    """Return the FliktClient for the current call.

    Remote: build a per-request client from the authenticated user's forwarded
    Clerk OAuth token. Local: a process-wide singleton from ``FLIKT_API_TOKEN``.
    This is the seam the server-tool tests monkeypatch.
    """
    if _REMOTE:
        from mcp.server.auth.middleware.auth_context import get_access_token

        access = get_access_token()
        if access is None:
            raise FliktApiError(401, "Not authenticated — reconnect the Flikt connector in Claude.")
        return FliktClient(token=access.token)

    global _client
    if _client is None:
        _client = FliktClient()
    return _client


@asynccontextmanager
async def _client_for_request():
    """Yield the request's FliktClient, closing it afterward in remote mode
    (a fresh per-user client each call). Local mode yields the long-lived
    singleton and leaves it open."""
    client = _get_client()
    try:
        yield client
    finally:
        if _REMOTE:
            await client.aclose()


def _request_has_scope(scope: str) -> bool:
    """True if the current authenticated request carries ``scope``. Always True
    in local mode (the flk_ token's scopes are enforced backend-side)."""
    if not _REMOTE:
        return True
    from mcp.server.auth.middleware.auth_context import get_access_token

    access = get_access_token()
    return bool(access and scope in (access.scopes or []))


def _condense_project(p: dict) -> dict:
    """Trim a project payload to what an agent needs (full payloads carry
    portal-UI fields that just burn context)."""
    keys = (
        "id",
        "name",
        "location",
        "status",
        "submission_status",
        "submission_id",
        "total_pages",
        "total_conflicts",
        "severity_counts",
        "ball_in_court_counts",
        "warning_message",
        "created_at",
    )
    return {k: p[k] for k in keys if k in p}


@mcp.tool(
    annotations=ToolAnnotations(
        title="List Flikt projects",
        readOnlyHint=True,
        destructiveHint=False,
        openWorldHint=False,
    )
)
async def list_projects(name: str | None = None, max_results: int = 25) -> str:
    """List the Flikt projects in this account, newest first, with conflict
    counts by severity and the latest review status. Pass part of a project's
    name to find it. Returns at most max_results projects and the total."""
    async with _client_for_request() as client:
        projects = await client.list_projects()
    if name and (wanted := name.strip().casefold()):
        projects = [p for p in projects if wanted in str(p.get("name") or "").casefold()]
    projects = sorted(projects, key=lambda p: str(p.get("created_at") or ""), reverse=True)
    shown = projects[: max(1, max_results)]
    out: dict[str, Any] = {"total": len(projects), "projects": [_condense_project(p) for p in shown]}
    if len(shown) < len(projects):
        out["note"] = f"Showing the newest {len(shown)} of {len(projects)}. Pass name to find an older project."
    return json.dumps(out, indent=2)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Get project summary",
        readOnlyHint=True,
        destructiveHint=False,
        openWorldHint=False,
    )
)
async def get_project(project_id: str) -> str:
    """Get one project's summary: review status, page counts, open-conflict
    severity rollup, and the latest submission id (needed for run_review)."""
    async with _client_for_request() as client:
        return json.dumps(_condense_project(await client.get_project(project_id)), indent=2)


@mcp.tool(
    annotations=ToolAnnotations(
        title="List coordination conflicts",
        readOnlyHint=True,
        destructiveHint=False,
        openWorldHint=False,
    )
)
async def list_conflicts(
    project_id: str,
    severity: str | None = None,
    discipline: str | None = None,
    ball_in_court: str | None = None,
    max_results: int = 25,
) -> str:
    """List a project's open findings (type, title, severity, disciplines,
    location, sheets, description, recommended action, cost impact). 'type'
    separates conflicts from items to confirm. Filter by severity
    ('critical'/'high'/'medium'/'low'), discipline, or ball_in_court role.
    Returns at most max_results findings plus the project-level summary. If
    results_available is false, the findings are not available yet and
    'notice' says why."""
    async with _client_for_request() as client:
        data: Any = await client.list_conflicts(
            project_id,
            severity=severity,
            discipline=discipline,
            ball_in_court=ball_in_court,
        )
    out = customer_findings(data)
    total = len(out.get("conflicts", []))
    limit = max(1, max_results)
    if total > limit:
        out["conflicts"] = out["conflicts"][:limit]
        out["note"] = (
            f"Showing {limit} of {total} findings. "
            "Raise max_results or filter by severity/discipline to see the rest."
        )
    return json.dumps(out, indent=2)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Ask about a project's results",
        readOnlyHint=True,
        destructiveHint=False,
        openWorldHint=False,
    )
)
async def ask_project(project_id: str, question: str) -> str:
    """Ask a question about a project's review results — total cost exposure,
    counts by severity/discipline, top risks, schedule impact. Answers come
    straight from the project's conflict data."""
    if len(question) > _MAX_QUESTION_CHARS:
        return f"Question is too long (max {_MAX_QUESTION_CHARS} characters). Please shorten it."
    async with _client_for_request() as client:
        return json.dumps(customer_answer(await client.ask(project_id, question)), indent=2)


@mcp.tool(
    annotations=ToolAnnotations(
        title="Check review status",
        readOnlyHint=True,
        destructiveHint=False,
        openWorldHint=False,
    )
)
async def check_review_status(project_id: str) -> str:
    """Check whether a project's review is finished. Returns the latest
    submission status: 'uploaded' (validated, ready to run), 'processing'
    (review in progress — poll again in a few minutes), 'complete' (results
    ready: use list_conflicts / ask_project), or 'failed'."""
    async with _client_for_request() as client:
        p = await client.get_project(project_id)
    return json.dumps(
        {
            "project_id": p.get("id"),
            "submission_id": p.get("submission_id"),
            "submission_status": p.get("submission_status"),
            "progress_estimate_seconds": p.get("progress_estimate_seconds"),
            "warning_message": p.get("warning_message"),
            "error_message": p.get("error_message"),
        },
        indent=2,
    )


@mcp.tool(
    annotations=ToolAnnotations(
        title="Export RFI package (PDF)",
        readOnlyHint=False,
        destructiveHint=False,
        openWorldHint=False,
    )
)
async def save_rfis_pdf(project_id: str, save_path: str | None = None) -> str:
    """Export the project's RFI package — one ready-to-send RFI per open
    conflict — as a PDF.

    Saves the PDF to ``save_path`` on your machine. It must end in .pdf, and an
    existing file is never replaced."""
    async with _client_for_request() as client:
        pdf = await client.download_bulk_rfis_pdf(project_id)
    if not save_path:
        return "To save the RFI package, call this again with a save_path, e.g. ~/Downloads/flikt-rfis.pdf"
    # Contain the write to the user's home tree — a save_path coming from model
    # output (possibly influenced by returned conflict text) must not escape to
    # arbitrary filesystem locations.
    path = Path(save_path).expanduser().resolve()
    home = Path.home().resolve()
    if path != home and home not in path.parents:
        return f"Refusing to write outside your home directory ({home}). Pick a save_path under it."
    if path.suffix.lower() != ".pdf":
        return "Pick a save_path that ends in .pdf."
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as f:  # never replaces a file that is already there
            f.write(pdf)
    except FileExistsError:
        return f"{path} already exists. Pick a different name."
    return f"Saved RFI package ({len(pdf):,} bytes) to {path}"


@mcp.tool(
    annotations=ToolAnnotations(
        title="Start a plan review",
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=False,
        openWorldHint=False,
    )
)
async def run_review(project_id: str, submission_id: str | None = None) -> str:
    """Start the review for a project's uploaded plan set. Requires a token
    with the 'start reviews' permission and an uploaded (validated)
    submission that the account's subscription fully covers — anything that
    would require payment is refused with instructions. If submission_id is
    omitted, the project's latest submission is used when it is ready to run.
    Reviews take a while: poll check_review_status afterwards."""
    if _RUN_SCOPE_GATING and not _request_has_scope(_RUN_SCOPE):
        return (
            "This connection isn't authorized to start reviews. Reconnect the Flikt "
            "connector and grant the 'start reviews' permission, or start the review "
            "from the Flikt portal."
        )
    async with _client_for_request() as client:
        if submission_id is None:
            p = await client.get_project(project_id)
            if p.get("submission_status") != "uploaded" or not p.get("submission_id"):
                return (
                    f"Project's latest submission is '{p.get('submission_status')}', not ready to "
                    "run. A review can start only from an 'uploaded' (validated) submission — "
                    "upload and validate a plan set in the Flikt portal first, or pass an "
                    "explicit submission_id."
                )
            submission_id = p["submission_id"]
        result = await client.run_review(project_id, submission_id)
    return json.dumps(result, indent=2)


# Resolved lazily so local mode never imports the auth module (and its
# pyjwt/cryptography deps).
_RUN_SCOPE = "reviews:run"
# MCP-layer run-scope gating is OFF by default: Clerk issues only standard OIDC
# scopes (profile/email/offline_access), so there is no custom run scope to
# check, and the backend's 402 spend-guard is the real control on starting
# reviews. Set FLIKT_MCP_GATE_RUN_SCOPE=1 to enforce a custom run scope if one
# is ever configured on the Clerk OAuth app.
_RUN_SCOPE_GATING = os.environ.get("FLIKT_MCP_GATE_RUN_SCOPE", "").lower() in ("1", "true", "yes")
if _REMOTE:
    from flikt_mcp.auth import SCOPE_RUN as _RUN_SCOPE

    # The hosted server cannot write to the user's computer, so it does not
    # offer a tool that says it exports a file.
    mcp.remove_tool("save_rfis_pdf")


def main() -> None:
    if _REMOTE:
        mcp.run(transport="streamable-http")
    else:
        mcp.run()


if __name__ == "__main__":
    main()
