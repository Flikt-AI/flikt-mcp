"""What findings and answers may pass on, and what they must never lose."""

from __future__ import annotations

import json

import pytest

from flikt_mcp.client import FliktApiError
from flikt_mcp.fields import customer_answer, customer_finding, customer_findings


def test_empty_report_with_a_message_never_reads_as_clean():
    out = customer_findings(
        {
            "project_name": "T",
            "conflicts": [],
            "summary": {"total": 0},
            "message": "In progress.",
            "future": 1,
        }
    )
    assert out == {"project_name": "T", "notice": "In progress.", "results_available": False}


def test_clean_report_keeps_its_zero_totals():
    out = customer_findings({"project_name": "T", "conflicts": [], "summary": {"total": 0}})
    assert out["conflicts"] == []
    assert out["summary"] == {"conflicts": 0}
    assert "notice" not in out


def test_document_page_without_a_title_is_still_cited():
    out = customer_finding(
        {
            "id": "1",
            "source_pages": [
                {"sheet_number": "SPEC-p2"},
                {"sheet_number": "SPEC-p9"},
                {"sheet_number": "0a1b2c3d_A-400_p1"},
            ],
            "spec_section_refs": [{"label": "Calcs p.2", "spec_sheet_number": "SPEC-p2"}],
        }
    )
    assert out["type"] == "Conflict"
    assert out["sheets"] == ["A-400"]
    assert out["document_references"] == ["Calcs p.2", "Document page 9"]


def test_building_scope_uses_words_not_ids():
    out = customer_finding(
        {"id": "1", "building_scope": {"scope": "some", "applies": ["b1"], "check": {"b2": []}}}
    )
    assert out["applies_to"] == "Some buildings"
    assert out["check_other_buildings"] is True
    assert "b1" not in json.dumps(out)


def test_locked_findings_are_explained():
    assert "locked_note" in customer_findings({"conflicts": [], "summary": {"locked": 3}})


@pytest.mark.parametrize("rebuild", [customer_findings, customer_answer])
@pytest.mark.parametrize("bad", [None, [], "x"])
def test_unreadable_reply_is_an_error_not_an_empty_report(rebuild, bad):
    with pytest.raises(FliktApiError, match="could not read"):
        rebuild(bad)


def test_answer_keeps_figures_risks_and_citations():
    out = customer_answer(
        {
            "matched": True,
            "summary": "F1 leads.",
            "answer": {"locked_count": 0, "future": 1, "top_risks": [{"id": "uuid", "title": "Beam"}]},
            "citations": [{"finding_id": "F1", "title": "Beam", "sheets": ["S-1", "SPEC-p4"], "future": 1}],
        }
    )
    assert out == {
        "matched": True,
        "summary": "F1 leads.",
        "answer": {"locked_count": 0, "top_risks": [{"title": "Beam"}]},
        "citations": [{"finding_id": "F1", "title": "Beam", "sheets": ["S-1", "Document page 4"]}],
    }
