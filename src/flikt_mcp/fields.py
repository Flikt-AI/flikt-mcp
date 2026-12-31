"""What each tool passes on to Claude, by name.

Every reply is rebuilt from the lists below, so a field the API adds later
reaches the conversation only after someone adds it here. Empty values are
dropped to keep replies short.
"""

from __future__ import annotations

from typing import Any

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

_ANSWER_FIELDS = ("question", "matched", "answer", "summary")


def _pick(row: dict, names: dict[str, str]) -> dict:
    return {new: row[old] for old, new in names.items() if row.get(old) not in (None, "", [])}


def _sheets(finding: dict) -> list[str]:
    """Sheet numbers as printed on the drawings, once each."""
    pages = finding.get("source_pages") or []
    labels = [p.get("display_label") or p.get("sheet_number") for p in pages if isinstance(p, dict)]
    # Pages of non-drawing documents are named under document_references.
    return list(dict.fromkeys(label for label in labels if label and not label.startswith("SPEC-p")))


def _spec_references(finding: dict) -> list[str]:
    refs = finding.get("spec_section_refs") or []
    labels = [r.get("label") or r.get("section_number") for r in refs if isinstance(r, dict)]
    return list(dict.fromkeys(label for label in labels if label))


def customer_finding(finding: dict) -> dict:
    out: dict[str, Any] = {
        "finding_id": finding.get("source_conflict_id") or finding.get("id"),
        "type": _FINDING_TYPES.get(finding.get("finding_kind"), "Other"),
    }
    out.update(_pick(finding, _FINDING_FIELDS))
    disciplines = list(
        dict.fromkeys(d for d in (finding.get("discipline_a"), finding.get("discipline_b")) if d)
    )
    if disciplines:
        out["disciplines"] = disciplines
    if sheets := _sheets(finding):
        out["sheets"] = sheets
    if refs := _spec_references(finding):
        out["document_references"] = refs
    if finding.get("_locked"):
        out["locked"] = True
    return out


def customer_findings(data: dict) -> dict:
    """The list_conflicts reply: project, findings, totals and filter values."""
    out = _pick(data, {"project_name": "project_name", "project_location": "project_location"})
    out["conflicts"] = [customer_finding(f) for f in data.get("conflicts") or []]
    out["summary"] = _pick(data.get("summary") or {}, _SUMMARY_FIELDS)
    filters = data.get("filters") or {}
    out["filters"] = _pick(
        filters, {"disciplines": "disciplines", "ball_in_court_roles": "ball_in_court_roles"}
    )
    out.update(_pick(data, {"warning_message": "warning_message"}))
    return out


def customer_answer(data: dict) -> dict:
    """The ask_project reply: the question, the answer and its summary."""
    return {k: data[k] for k in _ANSWER_FIELDS if k in data}
