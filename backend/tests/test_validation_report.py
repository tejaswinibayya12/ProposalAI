from docx import Document

from app.agents.implementations.validation_agent import ValidationAgent
from app.generators.validation_report_generator import generate


def report_content(path):
    doc = Document(path)
    return "\n".join(
        [paragraph.text for paragraph in doc.paragraphs]
        + [cell.text for table in doc.tables for row in table.rows for cell in row.cells]
    )


def test_report_includes_each_issue_actions_checks_and_scope(tmp_path):
    state = {
        "rfp": {"requirements": [
            {"id": "REQ-1", "source_document": ""},
            {"id": "REQ-2", "source_document": ""},
        ]},
        "requirement_mapping": {"items": [
            {"requirement_id": "REQ-1", "status": "MATCHED", "evidence_sources": []},
            {"requirement_id": "REQ-2", "status": "CLARIFICATION_REQUIRED", "evidence_sources": [], "notes": "Confirm availability"},
        ]},
        "gap_analysis": {"gaps": [{"type": "Technology", "description": "Integration details missing",
                                    "related_requirements": ["REQ-2"], "mitigation": "Ask customer"}],
                         "clarification_questions": ["Which interface is required?"]},
    }
    state["requirement_mapping"]["items"].append(
        {"requirement_id": "REQ-3", "status": "MATCHED", "evidence_sources": []}
    )
    state["validation_results"], _ = ValidationAgent().run(state)

    content = report_content(generate(state, tmp_path))

    assert "ISSUES FOUND" in content
    assert "Issue 1: Requirements have source reference" in content
    assert "REQ-1, REQ-2" in content
    assert "Issue 2: Every requirement mapped" in content
    assert "Mappings for unknown requirements: REQ-3" in content
    assert "Issue 3: Matched requirements cite evidence" in content
    assert "Recommended action:" in content
    assert "All checks" in content
    assert "Requirements extracted" in content
    assert "Cost estimate: not available; checks for this area were not run" in content
    assert "does not guarantee completeness" in content
    assert "REQ-2: CLARIFICATION REQUIRED. Notes: Confirm availability" in content
    assert "Integration details missing" in content
    assert "Suggested mitigation: Ask customer" in content
    assert "Which interface is required?" in content


def test_report_does_not_claim_success_without_checks(tmp_path):
    content = report_content(generate({"validation_results": {"passed": True, "checks": []}}, tmp_path))
    assert "NOT RUN" in content
    assert "No validation checks were recorded" in content


def test_report_handles_older_results_with_missing_details(tmp_path):
    content = report_content(generate({"validation_results": {
        "passed": False, "checks": [{"name": "Legacy check", "passed": False, "detail": ""}],
    }}, tmp_path))
    assert "Issue 1: Legacy check" in content
    assert "No specific detail was recorded" in content
    assert "rerun validation" in content
