"""Draft responses + coverage report. Pure Python (no pydantic / DB needed)."""
import tempfile
from pathlib import Path
from docx import Document
from app import responses as R
from app.deliverables import resolve_plan, DELIVERABLES
from app.generators.registry import GENERATORS
from app.generators.gap_report_generator import coverage

REQS = [{"id": "REQ-001", "description": "The solution must support single sign on with Azure AD", "category": "Technical", "priority": "Mandatory", "mapping": {"status": "MATCHED", "evidence_sources": ["chunk-a"]}},
        {"id": "REQ-002", "description": "Vendor shall provide 24x7 support", "category": "Non-Functional", "priority": "Mandatory", "mapping": {"status": "PARTIALLY_MATCHED", "evidence_sources": ["chunk-a"]}},
        {"id": "REQ-003", "description": "Must run on a mainframe", "category": "Technical", "priority": "Mandatory", "mapping": {"status": "UNSUPPORTED", "evidence_sources": []}}]
EV = [{"chunk_id": "chunk-a", "doc_id": "doc-a", "project_id": "project-a", "project_name": "A",
       "source": "A.pdf", "page": 4, "section": "Security", "doc_type": "capability",
       "text": "We deliver single sign on using Azure AD for portals. Our support desk operates around the clock with follow the sun coverage."}]


def test_demo_drafts_quote_evidence_and_never_claim_unsupported():
    items = {i["requirement_id"]: i for i in R.demo_drafts({"requirements": REQS, "evidence": EV})["items"]}
    assert "single sign on" in items["REQ-001"]["response"] and items["REQ-001"]["evidence"][0]["page"] == 4 and not items["REQ-001"]["needs_input"]
    assert items["REQ-002"]["needs_input"] and "partially" in items["REQ-002"]["response"]
    assert items["REQ-003"]["response"] == R.PLACEHOLDER and items["REQ-003"]["evidence"] == []


def test_guardrails_strip_invented_citations_and_unsupported_claims():
    llm = {"items": [{"requirement_id": "REQ-001", "response": "Yes.", "evidence": [{"chunk_id": "fake"}, {"chunk_id": "chunk-a"}], "needs_input": False},
                     {"requirement_id": "REQ-003", "response": "Yes we run on mainframes!", "evidence": [{"chunk_id": "chunk-a"}], "needs_input": False}]}
    out = {i["requirement_id"]: i for i in R.enforce_guardrails(llm, {"requirements": REQS, "evidence": EV})["items"]}
    assert [c["source"] for c in out["REQ-001"]["evidence"]] == ["A.pdf"]            # FAKE.pdf was never retrieved
    assert out["REQ-003"]["response"] == R.PLACEHOLDER and out["REQ-003"]["needs_input"]
    assert out["REQ-002"]["response"] == R.PLACEHOLDER                               # drafter skipped it -> placeholder, no invented claim
    assert list(out) == ["REQ-001", "REQ-002", "REQ-003"]


def test_approval_is_blocked_only_for_empty_or_placeholder_answers():
    assert not R.can_approve("", R.PLACEHOLDER)[0] and not R.can_approve("[INPUT REQUIRED] todo", "x")[0] and not R.can_approve("", "")[0]
    assert R.can_approve("Written by the security lead.", R.PLACEHOLDER)[0] and R.can_approve("", "We meet this requirement.")[0]
    assert R.can_approve("We will validate the approach with the delivery team before confirming.", R.PLACEHOLDER)[0]


def test_missing_kb_response_suggestion_is_generated_by_llm(monkeypatch):
    from app import service

    calls = {}
    def fake_text(system, user):
        calls["system"] = system
        calls["user"] = user
        return "We will confirm the approach with our delivery team before making a commitment."

    monkeypatch.setattr(service.llm, "text", fake_text)

    suggestion = service.suggest_response_text(
        "Support real-time data synchronization", "Technical", "Mandatory"
    )

    assert suggestion == "We will confirm the approach with our delivery team before making a commitment."
    assert "[CONFIRMATION REQUIRED]" not in suggestion
    assert "Do not invent company capabilities" in calls["system"]
    assert "Support real-time data synchronization" in calls["user"]


def test_missing_kb_response_suggestion_reports_demo_mode(monkeypatch):
    from app import service

    def demo_mode(_system, _user):
        raise service.llm.DemoMode()

    monkeypatch.setattr(service.llm, "text", demo_mode)
    try:
        service.suggest_response_text("Requirement", "Technical", "Mandatory")
    except RuntimeError as exc:
        assert "unavailable in demo mode" in str(exc)
    else:
        raise AssertionError("Expected demo mode to disable LLM response suggestions.")


def test_human_edit_wins_and_summary_counts():
    items = R.enforce_guardrails(R.demo_drafts({"requirements": REQS, "evidence": EV}), {"requirements": REQS, "evidence": EV})["items"]
    rows = R.apply_overrides(items, {"REQ-001": {"edited": "Edited by reviewer", "status": "approved"}, "REQ-003": {"status": "rejected"}})
    assert rows[0]["final"] == "Edited by reviewer" and rows[0]["human_edited"] and rows[1]["review_status"] == "draft"
    assert R.review_summary(rows) == {"total": 3, "approved": 1, "rejected": 1, "draft": 1, "needs_input": 2}


def test_plan_for_response_draft_runs_only_what_it_needs():
    assert resolve_plan(["rfp_responses"])["agents"] == ["rfp", "retrieval", "mapping", "responses", "validation"]
    assert set(DELIVERABLES) <= set(GENERATORS)


def _state():
    items = R.enforce_guardrails(R.demo_drafts({"requirements": REQS, "evidence": EV}), {"requirements": REQS, "evidence": EV})["items"]
    return {"rfp": {"requirements": [{k: v for k, v in r.items() if k != "mapping"} | {"source_document": "rfp.pdf"} for r in REQS]},
            "requirement_mapping": {"items": [{"requirement_id": r["id"], "status": r["mapping"]["status"], "evidence_sources": r["mapping"]["evidence_sources"], "notes": ""} for r in REQS]},
            "gap_analysis": {"gaps": [{"type": "Capability", "description": "mainframe", "related_requirements": ["REQ-003"], "mitigation": "partner"}], "clarification_questions": ["q?"]},
            "responses": {"items": items}}


def test_response_document_shows_edits_and_unapproved_warning():
    st = _state(); st["review_overrides"] = {"REQ-001": {"edited": "Reviewer text", "status": "approved"}}
    with tempfile.TemporaryDirectory() as t:
        p = GENERATORS["rfp_responses"](st, Path(t)); d = Document(p)
        text = "\n".join(x.text for x in d.paragraphs) + "\n".join(c.text for tb in d.tables for r in tb.rows for c in r.cells)
    assert "1 of 3 responses have been approved" in text and "Reviewer text" in text and "APPROVED" in text and "INPUT REQUIRED" in text


def test_gap_report_contains_coverage_summary():
    summary, detail = coverage(_state())
    assert [r["requirements"] for r in summary] == [1, 1, 1, 0, 0] and summary[0]["share"] == "33%"
    assert detail[0]["status"] == "Matched" and detail[-1]["status"] == "Unsupported"
    with tempfile.TemporaryDirectory() as t:
        p = GENERATORS["gap_report"](_state(), Path(t)); d = Document(p)
        text = "\n".join(x.text for x in d.paragraphs)
    assert "3 requirements analysed" in text and "1 MANDATORY requirement(s) are not yet covered" in text
def test_rfp_response_document_requires_all_current_responses_approved():
    assert R.all_responses_approved(["REQ-001", "REQ-002"], {
        "REQ-001": "approved",
        "REQ-002": "draft",
    }) is False
    assert R.all_responses_approved(["REQ-001", "REQ-002"], {
        "REQ-001": "approved",
        "REQ-002": "approved",
    }) is True
    assert R.all_responses_approved([], {}) is False


