from app.agents.implementations.validation_agent import ValidationAgent


def test_validation_recomputes_costs_and_requires_rate_provenance():
    state = {
        "estimation": {
            "resources": [
                {"role": "Data Engineer", "person_weeks": 1, "hourly_rate": 100, "currency": "USD", "rate_source": None},
            ],
            "vendor_cost": 50, "infrastructure_cost": 0, "vendor_currency": "USD",
            "infrastructure_currency": "USD", "contingency_pct": 15,
            "vendor_cost_evidence": [],
        },
    }

    result = ValidationAgent().demo({"state": state})
    checks = {check["name"]: check for check in result["checks"]}

    assert checks["Cost arithmetic reproducible"]["passed"] is False
    assert checks["Every costed role has a rate source"]["passed"] is False


def test_validation_flags_unsupported_technology_and_overlong_wbs():
    state = {
        "rfp": {"timeline": "Delivery within 4 weeks", "requirements": []},
        "wbs": {"phases": [{"name": "Build", "tasks": [
            {"id": "build", "duration_weeks": 5, "effort_weeks": 5, "depends_on": []},
        ]}]},
        "solution_architecture": {
            "components": [{"name": "Hosting", "technology": "AWS"}],
            "technologies": ["AWS"], "data_flows": [],
        },
        "retrieval": {"evidence": []},
    }

    result = ValidationAgent().demo({"state": state})
    checks = {check["name"]: check for check in result["checks"]}

    assert checks["Architecture technologies appear in evidence"]["passed"] is False
    assert checks["WBS duration fits RFP timeline"]["passed"] is False


def test_failed_checks_identify_all_affected_records():
    state = {
        "rfp": {"requirements": [
            {"id": "REQ-1", "source_document": ""},
            {"id": "REQ-2", "source_document": ""},
            {"id": "REQ-2", "source_document": "rfp.pdf"},
        ], "timeline": "4 weeks"},
        "requirement_mapping": {"items": [
            {"requirement_id": "REQ-3", "status": "MATCHED", "evidence_sources": []},
        ]},
        "wbs": {"phases": [{"tasks": [
            {"id": "T1", "duration_weeks": 1, "effort_weeks": 0, "depends_on": ["missing"]},
            {"id": "T1", "duration_weeks": 1, "effort_weeks": 0, "depends_on": []},
        ]}]},
        "solution_architecture": {"components": [{"name": "A"}], "data_flows": [
            {"source": "A", "target": "B"}, {"source": "C", "target": "A"},
        ], "technologies": []},
        "proposal": {"sections": {"Executive Summary": "Summary"}},
    }

    checks = {c["name"]: c for c in ValidationAgent().demo({"state": state})["checks"]}

    assert "REQ-2" in checks["Requirement IDs unique"]["detail"]
    assert "REQ-1" in checks["Requirements have source reference"]["detail"]
    assert "REQ-2" in checks["Requirements have source reference"]["detail"]
    assert all(value in checks["Every requirement mapped"]["detail"] for value in ("REQ-1", "REQ-2", "REQ-3"))
    assert "T1 -> missing" in checks["WBS dependencies exist"]["detail"]
    assert "Cannot calculate critical path" in checks["WBS duration fits RFP timeline"]["detail"]
    assert all(value in checks["Data flows reference known components"]["detail"] for value in ("A -> B", "C -> A"))
    assert all(value in checks["Proposal sections complete"]["detail"] for value in ("Proposed Solution", "Timeline", "Risks"))


def test_cost_issue_details_include_amounts_and_all_currencies():
    state = {"estimation": {
        "resources": [{"role": "Engineer", "person_weeks": 1, "hourly_rate": 100, "currency": "USD"}],
        "vendor_cost": 50, "vendor_currency": "EUR", "vendor_cost_evidence": [],
    }}

    checks = {c["name"]: c for c in ValidationAgent().demo({"state": state})["checks"]}

    assert "recorded 50.0" in checks["Cost arithmetic reproducible"]["detail"]
    assert "evidence 0" in checks["Cost arithmetic reproducible"]["detail"]
    assert "Engineer: USD" in checks["Cost currency is consistent"]["detail"]
    assert "Vendor: EUR" in checks["Cost currency is consistent"]["detail"]
