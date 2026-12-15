from app.costing import estimation_fingerprint
from app.orchestration import nodes


def test_approval_fingerprint_changes_with_missing_roles_or_resources():
    original = {
        "missing_rates": ["QA Engineer", "Data Engineer"],
        "resources": [
            {"role": "Data Engineer", "person_weeks": 2, "hourly_rate": 1800, "currency": "INR"},
            {"role": "QA Engineer", "person_weeks": 1, "hourly_rate": None, "currency": None},
        ],
    }
    reordered = {
        "missing_rates": ["Data Engineer", "QA Engineer"],
        "resources": list(reversed(original["resources"])),
    }
    changed = {
        **reordered,
        "resources": [dict(row, person_weeks=row["person_weeks"] + 1) for row in reordered["resources"]],
    }

    fingerprint = estimation_fingerprint(original)

    assert fingerprint == estimation_fingerprint(reordered)
    assert fingerprint != estimation_fingerprint(changed)


def test_stale_approval_does_not_pass_missing_rate_gate(monkeypatch, tmp_path):
    old_estimation = {
        "missing_rates": ["Data Engineer"],
        "resources": [{"role": "Data Engineer", "person_weeks": 2, "hourly_rate": None, "currency": None}],
    }
    current_estimation = {
        "missing_rates": ["Data Engineer"],
        "resources": [{"role": "Data Engineer", "person_weeks": 3, "hourly_rate": None, "currency": None}],
    }
    state = {
        "project_id": "project",
        "estimation": current_estimation,
        "approval": {"fingerprint": estimation_fingerprint(old_estimation)},
        "approval_status": "approved",
        "selected_deliverables": ["cost"],
    }
    monkeypatch.setattr(nodes, "OUT_ROOT", tmp_path)
    monkeypatch.setattr(nodes.events, "emit", lambda *args, **kwargs: None)
    monkeypatch.setattr(nodes.checkpoints, "save", lambda *args, **kwargs: None)

    result = nodes.generate_node(state)

    assert result == {"approval_status": "pending"}


def test_approved_assumptions_are_included_in_estimation_assumptions():
    from app.agents.implementations.estimation_agent import EstimationAgent

    estimate = {
        "resources": [], "assumptions": [], "missing_rates": [],
        "vendor_cost": 0, "infrastructure_cost": 0, "contingency_pct": 15,
    }

    result = EstimationAgent().post(estimate, {
        "approved_rates": {}, "rate_overrides": {}, "rate_warnings": [],
        "vendor_costs": {"vendor_cost": 0, "infrastructure_cost": 0, "currency": None, "sources": []},
        "approved_assumptions": ["Client supplies test data"],
    })

    assert "Client supplies test data" in result["assumptions"]
