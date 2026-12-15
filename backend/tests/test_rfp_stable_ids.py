from datetime import datetime
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import app
from app import config

_database_url = config.DATABASE_URL
if not hasattr(sys.modules.get("app.db"), "Base"):
    config.DATABASE_URL = "sqlite://"
    spec = importlib.util.spec_from_file_location(
        "app._stable_requirement_db", Path(__file__).parent.parent / "app" / "db.py"
    )
    db = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = db
    spec.loader.exec_module(db)
    sys.modules["app.db"] = db
    app.db = db
else:
    db = sys.modules["app.db"]
config.DATABASE_URL = _database_url
from app import service
from app.deliverables import agent_fingerprint
from app.requirements import reconcile_requirement_ids, stable_requirement_key
from app.rfp_names import suggest_names


def test_reference_project_deletion_is_blocked_by_dependent_generation(monkeypatch):
    monkeypatch.setattr(service, "_running", {"rfp-project"})
    monkeypatch.setattr(service, "_processing", set())
    monkeypatch.setattr(service, "_deleting", set())

    assert not service.begin_reference_project_deletion("reference-project", ["rfp-project"])

    service._running.clear()
    assert service.begin_reference_project_deletion("reference-project", ["rfp-project"])
    service.end_project_deletion("reference-project")


def test_manual_requirement_edit_survives_reextraction():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    db.Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    session.add(db.Project(id="manual-edit-project", name="Test"))
    key = stable_requirement_key("Original requirement", "RFP.docx")
    row = db.Requirement(
        project_id="manual-edit-project", req_id="REQ-001", stable_key=key,
        description="Reviewer-edited requirement", category="Technical", priority="Mandatory",
        source_document="RFP.docx",
    )
    row.manual_override = True
    session.add(row)
    session.commit()

    state = {"requirements": [{"description": "Original requirement", "source_document": "RFP.docx",
                               "category": "Functional", "priority": "Mandatory", "page": None, "section": None}]}
    service.persist_requirements(session, "manual-edit-project", state)

    assert state["requirements"][0]["description"] == "Reviewer-edited requirement"
    session.close()
    engine.dispose()


def test_reextraction_preserves_requirement_ids_and_never_reuses_retired_ids():
    previous = [
        {"req_id": "REQ-001", "description": "Existing requirement", "source_document": "RFP.docx",
         "stable_key": stable_requirement_key("Existing requirement", "RFP.docx"), "retired": False},
        {"req_id": "REQ-005", "description": "Removed requirement", "source_document": "RFP.docx",
         "stable_key": stable_requirement_key("Removed requirement", "RFP.docx"), "retired": True},
    ]
    extracted = [
        {"description": "New requirement", "source_document": "RFP.docx"},
        {"description": "Existing requirement", "source_document": "RFP.docx"},
    ]

    reconciled = reconcile_requirement_ids(extracted, previous)

    assert [item["id"] for item in reconciled] == ["REQ-006", "REQ-001"]
    assert reconciled[0]["stable_key"] == stable_requirement_key("New requirement", "RFP.docx")


def test_inserted_requirement_preserves_approved_response_for_existing_text():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    db.Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    session.add(db.Project(id="project", name="Test"))
    key = stable_requirement_key("Existing requirement", "RFP.docx")
    session.add(db.Requirement(
        project_id="project", req_id="REQ-001", stable_key=key, retired=0,
        description="Existing requirement", category="Technical", priority="Mandatory", source_document="RFP.docx",
    ))
    session.add(db.RequirementResponse(
        project_id="project", req_id="REQ-001", stable_key=key, draft="AI draft",
        edited="Reviewer-approved text", status="approved",
    ))
    session.commit()

    rfp = {"requirements": [
        {"description": "New requirement", "category": "Scope", "priority": "Mandatory",
         "source_document": "RFP.docx"},
        {"description": "Existing requirement", "category": "Technical", "priority": "Mandatory",
         "source_document": "RFP.docx"},
    ]}
    service.persist_requirements(session, "project", rfp)
    service.save_responses(session, "project", {"items": [
        {"requirement_id": "REQ-001", "response": "Refreshed draft", "evidence": [],
         "mapping_status": "MATCHED", "needs_input": False},
    ]})

    response = session.query(db.RequirementResponse).one()
    assert rfp["requirements"][1]["id"] == "REQ-001"
    assert response.stable_key == key and response.edited == "Reviewer-approved text"
    assert response.status == "approved" and response.draft == "Refreshed draft"
    session.close()
    engine.dispose()


def test_changed_ai_draft_resets_approval_without_human_edit():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    db.Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    session.add(db.Project(id="project", name="Test"))
    key = stable_requirement_key("Existing requirement", "RFP.docx")
    session.add(db.Requirement(
        project_id="project", req_id="REQ-001", stable_key=key,
        description="Existing requirement", category="Technical", priority="Mandatory", source_document="RFP.docx",
    ))
    session.add(db.RequirementResponse(
        project_id="project", req_id="REQ-001", stable_key=key, draft="Old AI draft", status="approved",
    ))
    session.commit()

    service.save_responses(session, "project", {"items": [
        {"requirement_id": "REQ-001", "response": "New AI draft", "evidence": [],
         "mapping_status": "MATCHED", "needs_input": False},
    ]})

    response = session.query(db.RequirementResponse).one()
    assert response.status == "draft"
    assert response.draft_changed_since_approval is True
    assert response.draft_hash
    session.close()
    engine.dispose()


def test_first_generation_instruction_change_does_not_invalidate_rfp(monkeypatch):
    timestamp = datetime(2026, 1, 1)
    state = {
        "rfp": {"requirements": []},
        "completed": ["rfp", "validation"],
        "generation_instructions": "",
        "knowledge_base_updated_at": timestamp.isoformat(),
        "uploaded_documents": [],
        "validation_results": {"passed": True},
    }
    state["agent_fingerprints"] = {"rfp": agent_fingerprint("rfp", state, {}), "validation": "old"}

    class FakeSession:
        def get(self, model, key):
            if model is db.Project:
                return SimpleNamespace(upload_session_id="upload")
            return SimpleNamespace(id="upload", knowledge_base_status="ready", updated_at=timestamp)

        def query(self, *args):
            return SimpleNamespace(filter_by=lambda **kwargs: SimpleNamespace(all=lambda: []))

        def close(self):
            pass

    captured = {}
    class FakeThread:
        def __init__(self, target, args, daemon):
            captured["state"] = args[1]

        def start(self):
            pass

    monkeypatch.setattr(service.db, "SessionLocal", FakeSession)
    monkeypatch.setattr(service, "review_overrides", lambda pid: {})
    monkeypatch.setattr(service.checkpoints, "load", lambda pid: state)
    monkeypatch.setattr(service.events, "reset", lambda pid: None)
    monkeypatch.setattr(service.events, "emit", lambda *args, **kwargs: None)
    monkeypatch.setattr(service.threading, "Thread", FakeThread)

    service.start_generation("project", ["rfp_report"], "new instructions", [])

    assert "rfp" in captured["state"]["completed"]
    assert "validation" not in captured["state"]["completed"]


def test_rfp_name_suggestion_is_heuristic_and_uses_only_document_prefix():
    suggestion = suggest_names("request.docx", [
        {"text": "Customer: ApexBank\nProject Name: Fraud Risk Platform\n" + ("x" * 4000)},
        {"text": "Title: Must not be read"},
    ])
    assert suggestion == {
        "suggested_name": "Fraud Risk Platform",
        "project_name": "Fraud Risk Platform",
        "client_name": "ApexBank",
    }


def test_rfp_name_suggestion_recognizes_markdown_heading_and_falls_back_without_text():
    suggestion = suggest_names("request.docx", [
        {"text": "# Project Name\nEnterprise Claims Modernization\nCustomer: ApexBank"},
    ])
    assert suggestion["suggested_name"] == "Enterprise Claims Modernization"
    assert suggestion["client_name"] == "ApexBank"
    assert suggest_names("ApexBank_RFP_Final.pdf", [])["suggested_name"] == "ApexBank RFP Final"
