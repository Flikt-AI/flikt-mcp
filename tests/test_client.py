"""FliktClient tests — httpx.MockTransport, no network, no MCP SDK needed."""

from __future__ import annotations

import json

import httpx
import pytest

from flikt_mcp.client import DEFAULT_BASE_URL, FliktApiError, FliktClient


def _client_with(handler) -> FliktClient:
    c = FliktClient(token="flk_testtoken", base_url="https://api.test")
    c._client = httpx.AsyncClient(
        base_url="https://api.test",
        headers={"Authorization": "Bearer flk_testtoken"},
        transport=httpx.MockTransport(handler),
    )
    return c


class TestConstruction:
    def test_missing_token_fails_loud(self, monkeypatch):
        monkeypatch.delenv("FLIKT_API_TOKEN", raising=False)
        with pytest.raises(FliktApiError, match="FLIKT_API_TOKEN"):
            FliktClient()

    def test_env_token_and_default_base(self, monkeypatch):
        monkeypatch.setenv("FLIKT_API_TOKEN", "flk_env")
        c = FliktClient()
        assert c._base_url == DEFAULT_BASE_URL
        assert c._client.headers["Authorization"] == "Bearer flk_env"

    def test_base_url_env_override(self, monkeypatch):
        monkeypatch.setenv("FLIKT_API_TOKEN", "flk_env")
        monkeypatch.setenv("FLIKT_API_BASE", "https://staging.example/")
        assert FliktClient()._base_url == "https://staging.example"


class TestRequests:
    @pytest.mark.asyncio
    async def test_bearer_header_sent(self):
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["auth"] = request.headers.get("Authorization")
            return httpx.Response(200, json=[])

        c = _client_with(handler)
        await c.list_projects()
        assert seen["auth"] == "Bearer flk_testtoken"

    @pytest.mark.asyncio
    async def test_list_conflicts_passes_filters(self):
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["params"] = dict(request.url.params)
            return httpx.Response(200, json={"conflicts": []})

        c = _client_with(handler)
        await c.list_conflicts("p1", severity="critical", discipline="Mechanical")
        assert seen["params"]["severity"] == "critical"
        assert seen["params"]["discipline"] == "Mechanical"
        assert seen["params"]["status"] == "open"
        assert "ball_in_court" not in seen["params"]  # None filters omitted

    @pytest.mark.asyncio
    async def test_ask_urlencodes_question(self):
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["q"] = request.url.params.get("q")
            return httpx.Response(200, json={"matched": True})

        c = _client_with(handler)
        await c.ask("p1", "what's my total cost exposure?")
        assert seen["q"] == "what's my total cost exposure?"

    @pytest.mark.asyncio
    async def test_pdf_content_returned_as_bytes(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"%PDF-fake", headers={"content-type": "application/pdf"})

        c = _client_with(handler)
        pdf = await c.download_bulk_rfis_pdf("p1")
        assert pdf.startswith(b"%PDF-")

    @pytest.mark.asyncio
    async def test_run_review_posts(self):
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["method"] = request.method
            seen["path"] = request.url.path
            return httpx.Response(202, json={"status": "queued"})

        c = _client_with(handler)
        out = await c.run_review("p1", "s1")
        assert seen["method"] == "POST"
        assert seen["path"] == "/api/projects/p1/submissions/s1/run"
        assert out["status"] == "queued"


class TestErrorMapping:
    @staticmethod
    def _erroring(status: int, detail: str):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(status, json={"detail": detail})

        return _client_with(handler)

    @pytest.mark.asyncio
    async def test_401_token_guidance(self):
        c = self._erroring(401, "Invalid or revoked API token.")
        with pytest.raises(FliktApiError, match="Settings → API access"):
            await c.list_projects()

    @pytest.mark.asyncio
    async def test_402_passes_backend_message_verbatim(self):
        detail = "Subscription page budget is insufficient for this run (150 pages needed, 100 remaining this cycle)."
        c = self._erroring(402, detail)
        with pytest.raises(FliktApiError) as exc:
            await c.run_review("p1", "s1")
        assert str(exc.value) == detail
        assert exc.value.status_code == 402

    @pytest.mark.asyncio
    async def test_404_friendly(self):
        c = self._erroring(404, "Not found")
        with pytest.raises(FliktApiError, match="list_projects"):
            await c.get_project("nope")

    @pytest.mark.asyncio
    async def test_network_error_does_not_leak_host(self):
        """Unreachable-API errors must name the failure class, not the base URL
        (which can be an internal host) — SEC-07."""

        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("boom")

        c = _client_with(handler)
        with pytest.raises(FliktApiError) as exc:
            await c.list_projects()
        msg = str(exc.value)
        assert "ConnectError" in msg
        assert "api.test" not in msg  # base URL not leaked
        assert "boom" not in msg  # raw exception text not leaked

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("status", "response"),
        [
            (502, {"text": "<html>gateway 192.0.2.1</html>"}),
            (500, {"text": "raw 192.0.2.1"}),
            (503, {"json": ["192.0.2.1"]}),
            (504, {"json": {"other": "192.0.2.1"}}),
            (520, {"content": b""}),
        ],
    )
    async def test_outage_gives_a_plain_message_never_the_body(self, status, response):
        c = _client_with(lambda request: httpx.Response(status, **response))
        with pytest.raises(FliktApiError) as exc:
            await c.list_projects()
        assert str(exc.value) == f"Flikt is temporarily unavailable ({status}). Try again in a minute."

    @pytest.mark.asyncio
    async def test_unreadable_refusal_gives_a_plain_message(self):
        c = _client_with(lambda request: httpx.Response(403, text="<html>192.0.2.1</html>"))
        with pytest.raises(FliktApiError) as exc:
            await c.list_projects()
        assert str(exc.value) == "Flikt could not complete this request (403)."

    @pytest.mark.asyncio
    async def test_api_explanation_still_reaches_the_reader(self):
        with pytest.raises(FliktApiError, match="Report is not ready"):
            await self._erroring(409, "Report is not ready").list_projects()

    @pytest.mark.asyncio
    async def test_coded_refusal_shows_only_its_message(self):
        body = {"detail": {"error": "some_code", "message": "Exports come with the full review."}}
        c = _client_with(lambda request: httpx.Response(402, json=body))
        with pytest.raises(FliktApiError) as exc:
            await c.download_bulk_rfis_pdf("p1")
        assert str(exc.value) == "Exports come with the full review."

    @pytest.mark.asyncio
    async def test_validation_problems_are_readable(self):
        body = {"detail": [{"loc": ["query", "q"], "msg": "Text is too long", "input": "x"}]}
        c = _client_with(lambda request: httpx.Response(422, json=body))
        with pytest.raises(FliktApiError) as exc:
            await c.list_projects()
        assert str(exc.value) == "Flikt API error (422): Text is too long"


class TestServerTools:
    """Smoke the FastMCP layer: tool registration + the condense/truncate logic.
    Skipped wholesale when the mcp SDK isn't installed."""

    @pytest.fixture(autouse=True)
    def _require_mcp(self):
        pytest.importorskip("mcp")

    def test_all_tools_registered(self):
        from flikt_mcp import server

        # FastMCP keeps a tool manager; assert our seven tools are present.
        names = {t.name for t in server.mcp._tool_manager.list_tools()}
        assert names == {
            "list_projects",
            "get_project",
            "list_conflicts",
            "ask_project",
            "check_review_status",
            "save_rfis_pdf",
            "run_review",
        }

    def test_all_tools_have_directory_annotations(self):
        """Connectors-directory hard gate: every tool must carry a title and
        either readOnlyHint or destructiveHint (missing annotations are the #1
        rejection reason). Lock it so a new tool can't ship un-annotated."""
        from flikt_mcp import server

        for t in server.mcp._tool_manager.list_tools():
            ann = t.annotations
            assert ann is not None, f"{t.name}: missing annotations"
            assert ann.title, f"{t.name}: missing annotations.title"
            for hint in ("readOnlyHint", "destructiveHint", "openWorldHint"):
                assert getattr(ann, hint) is not None, f"{t.name}: needs an explicit {hint}"

    def test_read_tools_are_read_only(self):
        """The five browse/ask tools must declare readOnlyHint=True; the two
        write/action tools (export, run) must not."""
        from flikt_mcp import server

        ro = {t.name: t.annotations.readOnlyHint for t in server.mcp._tool_manager.list_tools()}
        for name in ("list_projects", "get_project", "list_conflicts", "ask_project", "check_review_status"):
            assert ro[name] is True, f"{name} should be readOnlyHint=True"
        for name in ("save_rfis_pdf", "run_review"):
            assert ro[name] is False, f"{name} should not be readOnlyHint=True"

    @pytest.mark.asyncio
    async def test_list_conflicts_truncates(self, monkeypatch):
        from flikt_mcp import server

        class FakeClient:
            async def list_conflicts(self, project_id, **kw):
                return {"conflicts": [{"id": str(i)} for i in range(40)], "summary": {}}

        monkeypatch.setattr(server, "_get_client", lambda: FakeClient())
        out = json.loads(await server.list_conflicts("p1", max_results=25))
        assert len(out["conflicts"]) == 25
        assert "Showing 25 of 40" in out["note"]

    @pytest.mark.asyncio
    async def test_list_conflicts_passes_only_listed_fields(self, monkeypatch):
        from flikt_mcp import server

        class FakeClient:
            async def list_conflicts(self, project_id, **kw):
                return {
                    "project_name": "Test Tower",
                    "future_top_level": "x",
                    "conflicts": [
                        {
                            "id": "uuid-1",
                            "source_conflict_id": "F001",
                            "finding_kind": "coordination_note",
                            "severity": "high",
                            "title": "Beam depth",
                            "discipline_a": "Structural",
                            "discipline_b": "Structural",
                            "estimated_cost_impact_low": 0.0,
                            "source_pages": [
                                {"sheet_number": "key_S-1_p1", "display_label": "S-1"},
                                {"sheet_number": "S-1", "display_label": None},
                                {"sheet_number": "SPEC-p2", "display_label": None},
                            ],
                            "spec_section_refs": [{"label": "Calcs p.2", "spec_sheet_number": "SPEC-p2"}],
                            "title_es": None,
                            "future_field": "x",
                        },
                        {"id": "uuid-2", "severity": "low", "_locked": True, "finding_kind": "future_kind"},
                    ],
                    "summary": {"total": 1, "coordination_notes": 1, "future_count": 0},
                    "filters": {"disciplines": ["Structural"], "future_filter": ["x"]},
                }

        monkeypatch.setattr(server, "_get_client", lambda: FakeClient())
        out = json.loads(await server.list_conflicts("p1"))
        assert out == {
            "project_name": "Test Tower",
            "conflicts": [
                {
                    "finding_id": "F001",
                    "type": "To confirm",
                    "severity": "high",
                    "title": "Beam depth",
                    "cost_impact_low": 0.0,
                    "disciplines": ["Structural"],
                    "sheets": ["S-1"],
                    "document_references": ["Calcs p.2"],
                },
                {"finding_id": "uuid-2", "type": "Other", "severity": "low", "locked": True},
            ],
            "summary": {"conflicts": 1, "to_confirm": 1},
            "filters": {"disciplines": ["Structural"]},
        }

    @pytest.mark.asyncio
    async def test_ask_project_passes_only_listed_fields(self, monkeypatch):
        from flikt_mcp import server

        class FakeClient:
            async def ask(self, project_id, question):
                return {"question": question, "matched": True, "answer": {"conflict_count": 1}, "summary": "One.", "future": 1}

        monkeypatch.setattr(server, "_get_client", lambda: FakeClient())
        out = json.loads(await server.ask_project("p1", "how many?"))
        assert out == {"question": "how many?", "matched": True, "answer": {"conflict_count": 1}, "summary": "One."}

    @pytest.mark.asyncio
    async def test_ask_project_rejects_overlong_question(self):
        """Cap forwarded question length (DoS / prompt-injection forward)."""
        from flikt_mcp import server

        out = await server.ask_project("p1", "x" * 301)
        assert "too long" in out.lower()

    @pytest.mark.asyncio
    async def test_save_rfis_pdf_refuses_path_escape(self, monkeypatch):
        """Local-mode write must not escape the user's home tree."""
        from flikt_mcp import server

        class FakeClient:
            async def download_bulk_rfis_pdf(self, project_id):
                return b"%PDF-1.4 fake"

        monkeypatch.setattr(server, "_get_client", lambda: FakeClient())
        out = await server.save_rfis_pdf("p1", "/etc/cron.d/evil")
        assert "Refusing to write outside" in out

    @pytest.mark.asyncio
    async def test_list_projects_is_short_newest_first_and_searchable(self, monkeypatch):
        from flikt_mcp import server

        class FakeClient:
            async def list_projects(self):
                return [{"id": str(i), "name": f"Tower {i}", "created_at": f"2026-01-{i:02d}"} for i in range(1, 31)]

        monkeypatch.setattr(server, "_get_client", lambda: FakeClient())
        out = json.loads(await server.list_projects())
        assert out["total"] == 30
        assert len(out["projects"]) == 25
        assert out["projects"][0]["name"] == "Tower 30"
        assert "newest 25 of 30" in out["note"]
        found = json.loads(await server.list_projects(name="tower 1", max_results=50))
        assert found["total"] == 11
        assert "note" not in found
        assert json.loads(await server.list_projects(name="none")) == {"total": 0, "projects": []}

    def test_hosted_server_leaves_out_the_file_export(self):
        import os
        import subprocess
        import sys

        env = {**os.environ, "FLIKT_MCP_REMOTE": "1", "CLERK_ISSUER": "https://login.test"}
        code = "from flikt_mcp import server; print(*[t.name for t in server.mcp._tool_manager.list_tools()])"
        names = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True)
        assert "list_projects" in names.stdout
        assert "save_rfis_pdf" not in names.stdout

    @pytest.mark.asyncio
    async def test_save_rfis_pdf_never_replaces_a_file(self, monkeypatch, tmp_path):
        from flikt_mcp import server

        class FakeClient:
            async def download_bulk_rfis_pdf(self, project_id):
                return b"%PDF-1.4 new"

        monkeypatch.setattr(server, "_get_client", lambda: FakeClient())
        monkeypatch.setattr(server.Path, "home", lambda: tmp_path)
        target = tmp_path / "rfis.pdf"
        assert "Saved" in await server.save_rfis_pdf("p1", str(target))
        target.write_bytes(b"mine")
        assert "already exists" in await server.save_rfis_pdf("p1", str(target))
        assert target.read_bytes() == b"mine"
        assert "ends in .pdf" in await server.save_rfis_pdf("p1", str(tmp_path / ".profile"))

    @pytest.mark.asyncio
    async def test_run_review_refuses_unready_submission(self, monkeypatch):
        from flikt_mcp import server

        class FakeClient:
            async def get_project(self, project_id):
                return {"id": project_id, "submission_status": "processing", "submission_id": "s1"}

        monkeypatch.setattr(server, "_get_client", lambda: FakeClient())
        out = await server.run_review("p1")
        assert "not ready to run" in out
