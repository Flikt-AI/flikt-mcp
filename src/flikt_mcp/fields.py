"""What findings and answers pass on to Claude, by name.

Both replies are rebuilt from the lists below, so a field the API adds later
reaches the conversation only after someone adds it here. Empty values are
dropped to keep replies short.
"""

from __future__ import annotations

import re
from typing import Any

from flikt_mcp.client import FliktApiError

_FINDING_TYPES = {
    None: "Conflict",
    "conflict": "Conflict",
    "coordination_note": "To confirm",
    "checked_no_conflict": "Checked, no conflict",
    "noted_no_action": "Noted, no action needed",
}

# API name -> name shown to Claude.
_FINDING_FIELDS = {
    "category_bucket": "category",
    "severity": "severity",
    "title": "title",
    "description": "description",
    "kind_reason": "what_to_confirm",
    "resolution_guidance": "recommended_action",
    "rfi_question": "rfi_question",
    "rfi_suggested_response": "rfi_suggested_response",
    "title_es": "title_es",
    "description_es": "description_es",
    "kind_reason_es": "what_to_confirm_es",
    "resolution_guidance_es": "recommended_action_es",
    "location_es": "location_es",
    "rfi_question_es": "rfi_question_es",
    "rfi_suggested_response_es": "rfi_suggested_response_es",
    "estimated_cost_impact_low": "cost_impact_low",
    "estimated_cost_impact_high": "cost_impact_high",
    "schedule_impact_days": "schedule_impact_days",
    "location_description": "location",
    "ball_in_court": "ball_in_court",
    "tags": "tags",
}

_SUMMARY_FIELDS = {
    "total": "conflicts",
    "critical": "critical",
    "high": "high",
    "medium": "medium",
    "low": "low",
    "coordination_notes": "to_confirm",
    "checked_no_conflict": "checked_no_conflict",
    "noted_no_action": "noted_no_action_needed",
    "items_reviewed": "items_reviewed",
    "resolved": "resolved",
    "withdrawn": "withdrawn",
    "locked": "locked",
    "estimated_total_cost_low": "total_cost_low",
    "estimated_total_cost_high": "total_cost_high",
}

_ANSWER_FIELDS = (
    "cost_low",
    "cost_high",
    "conflict_count",
    "by_severity",
    "by_discipline",
    "by_ball_in_court",
    "total_days",
    "max_days",
    "conflicts_with_impact",
    "locked_count",
)
_RISK_FIELDS = ("severity", "title", "cost_low", "cost_high")

_BUILDING_SCOPES = {
    "site_wide": "Site-wide",
    "all": "All buildings",
    "some": "Some buildings",
    "only": "One building",
}

_DOCUMENT_PAGE = re.compile(r"^SPEC-p(\d+)$")
_FILE_NAME_PARTS = re.compile(r"^[0-9a-f]{8}_|_p\d+$")


def _pick(row: dict, names: dict[str, str]) -> dict:
    return {new: row[old] for old, new in names.items() if row.get(old) not in (None, "", [])}


def _same_names(names: tuple[str, ...]) -> dict[str, str]:
    return {name: name for name in names}


def _require_dict(data: Any) -> dict:
    if not isinstance(data, dict):
        raise FliktApiError(502, "Flikt sent a reply this connector could not read. Please try again.")
    return data


def _unique(labels: list[str | None]) -> list[str]:
    return list(dict.fromkeys(label for label in labels if label))


def _page_label(name: str) -> str:
    """A sheet number as printed, or 'Document page N' for a non-drawing page."""
    if match := _DOCUMENT_PAGE.match(name):
        return f"Document page {match[1]}"
    return _FILE_NAME_PARTS.sub("", name)


def _citations(finding: dict) -> tuple[list[str], list[str]]:
    """The finding's (sheets, document references). A document page appears by
    its title when it has one, otherwise by page number, so no citation is lost."""
    refs = [r for r in finding.get("spec_section_refs") or [] if isinstance(r, dict)]
    titled = {r.get("spec_sheet_number") for r in refs}
    documents: list[str | None] = [r.get("label") or r.get("section_number") for r in refs]
    sheets: list[str | None] = []
    for page in finding.get("source_pages") or []:
        number = page.get("sheet_number") or ""
        if _DOCUMENT_PAGE.match(number):
            if number not in titled:
                documents.append(page.get("display_label") or _page_label(number))
        else:
            sheets.append(page.get("display_label") or _page_label(number))
    return _unique(sheets), _unique(documents)


def customer_finding(finding: dict) -> dict:
    out: dict[str, Any] = {
        "finding_id": finding.get("source_conflict_id") or finding.get("id"),
        "type": _FINDING_TYPES.get(finding.get("finding_kind"), "Other"),
    }
    out.update(_pick(finding, _FINDING_FIELDS))
    if disciplines := _unique([finding.get("discipline_a"), finding.get("discipline_b")]):
        out["disciplines"] = disciplines
    sheets, documents = _citations(finding)
    if sheets:
        out["sheets"] = sheets
    if documents:
        out["document_references"] = documents
    if scope := finding.get("building_scope"):
        out["applies_to"] = _BUILDING_SCOPES.get(scope.get("scope"), "Some buildings")
        if scope.get("check"):
            out["check_other_buildings"] = True
    if finding.get("_locked"):
        out["locked"] = True
    return out


def customer_findings(data: Any) -> dict:
    """The list_conflicts reply: project, findings, totals and filter values."""
    data = _require_dict(data)
    out = _pick(data, _same_names(("project_name", "project_location")))
    findings = data.get("conflicts") or []
    if message := data.get("message"):
        out["notice"] = message
        if not findings:
            # The message explains why there is no list to show. Zero totals
            # beside it would read as "nothing was found".
            out["results_available"] = False
            return out
    out["conflicts"] = [customer_finding(f) for f in findings]
    summary = _pick(data.get("summary") or {}, _SUMMARY_FIELDS)
    out["summary"] = summary
    if summary.get("locked"):
        out["locked_note"] = "Locked findings show their details once the full review is unlocked in Flikt."
    out["filters"] = _pick(data.get("filters") or {}, _same_names(("disciplines", "ball_in_court_roles")))
    out.update(_pick(data, _same_names(("warning_message",))))
    return out


def customer_answer(data: Any) -> dict:
    """The ask_project reply: the question, its answer and what it cites."""
    data = _require_dict(data)
    out = _pick(data, _same_names(("question", "matched", "summary")))
    answer = data.get("answer")
    if isinstance(answer, dict):
        figures = _pick(answer, _same_names(_ANSWER_FIELDS))
        if risks := answer.get("top_risks"):
            figures["top_risks"] = [_pick(risk, _same_names(_RISK_FIELDS)) for risk in risks]
        if figures:
            out["answer"] = figures
    if citations := data.get("citations"):
        out["citations"] = [
            {
                "finding_id": _page_label(str(c.get("finding_id") or "")),
                "title": c.get("title"),
                "sheets": _unique([_page_label(str(sheet)) for sheet in c.get("sheets") or []]),
            }
            for c in citations
        ]
    return out
