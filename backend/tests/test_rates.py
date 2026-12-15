import copy
import json
from pathlib import Path

from app.agents.implementations.estimation_agent import EstimationAgent
from app.costing import compute_cost
from app.generators.cost_excel_generator import generate as generate_cost_xlsx
from app.generators.proposal_ppt_generator import generate as generate_proposal_ppt
from app.generators.resource_excel_generator import generate as generate_resource_xlsx
from app.rates import parse_rates, parse_vendor_costs

FIXTURES = Path(__file__).parent / "fixtures"


def _evidence(filename, source, project_id="project-a", project_name="A"):
    return {
        "doc_type": "rate",
        "source": source,
        "doc_id": source,
        "project_id": project_id,
        "project_name": project_name,
        "text": (FIXTURES / filename).read_text(encoding="utf-8"),
    }


def test_real_docx_and_xlsx_rate_cards_parse_all_roles_and_currency():
    docx = _evidence("apexbank_rate_card_docx.txt", "04_Service_Catalog_and_Rate_Card.docx")
    xlsx = _evidence("apexbank_rate_card_xlsx.txt", "07_WBS_Resource_Cost_Analysis.xlsx")

    docx_rates = parse_rates([docx])
    xlsx_rates = parse_rates([xlsx])

    assert {role: row["rate"] for role, row in docx_rates.items()} == {
        "Engagement Manager": 2200, "Business Analyst": 1500, "Solution Architect": 2400,
        "Data Engineer": 1800, "Data Modeler": 1900, "BI Developer": 1600,
        "ML Engineer": 2100, "QA Engineer": 1300, "Cloud/DevOps Engineer": 1900,
        "Security Engineer": 2200, "Technical Writer/Trainer": 1100,
    }
    assert {role: row["rate"] for role, row in xlsx_rates.items()} == {
        "Engagement Manager": 2300, "Retail Business Analyst": 1600, "Solution Architect": 2500,
        "Data Engineer": 1850, "Data Modeler": 1950, "BI Developer": 1650,
        "ML Engineer": 2200, "API Developer": 1900, "QA Engineer": 1350,
        "Cloud/DevOps Engineer": 2000, "Security Engineer": 2250,
        "Technical Writer/Trainer": 1150,
    }
    assert all(row["currency"] == "INR" for row in [*docx_rates.values(), *xlsx_rates.values()])
    assert docx_rates["Engagement Manager"]["source"] == docx["source"]
    assert docx_rates["Engagement Manager"]["doc_id"] == docx["doc_id"]
    assert xlsx_rates["Engagement Manager"]["project_id"] == xlsx["project_id"]


def test_rate_parser_supports_currency_symbols_separators_and_compact_rows():
    rates = parse_rates([{
        "doc_type": "rate",
        "source": "compact.txt",
        "text": (
            "Senior Data Lead: ₹1,800 per hour\n"
            "Cloud Engineer | $1,250/hr\n"
            "Data Modeler 1,100\n"
            "BI Developer: €1,300/hour\n"
            "QA Engineer: £900 per hour\n"
            "Architect: INR 2,000 per hour\n"
            "FTE 4\nDuration 12 weeks\nEstimated Cost (INR) 500000"
        ),
    }])

    assert {role: (row["rate"], row["currency"]) for role, row in rates.items()} == {
        "Senior Data Lead": (1800, "INR"), "Cloud Engineer": (1250, "USD"),
        "Data Modeler": (1100, None), "BI Developer": (1300, "EUR"),
        "QA Engineer": (900, "GBP"), "Architect": (2000, "INR"),
    }


def test_rate_conflicts_are_deterministic_and_warn():
    docx = _evidence("apexbank_rate_card_docx.txt", "04_Service_Catalog_and_Rate_Card.docx", "z-project", "Z Project")
    xlsx = _evidence("apexbank_rate_card_xlsx.txt", "07_WBS_Resource_Cost_Analysis.xlsx", "a-project", "A Project")
    warnings = []

    preferred = parse_rates([xlsx, docx], preferred_project_id="z-project", warnings=warnings)
    assert preferred["Engagement Manager"]["rate"] == 2200
    assert any("Engagement Manager" in warning and "conflict" in warning.lower() for warning in warnings)

    default = parse_rates([docx, xlsx])
    assert default["Engagement Manager"]["rate"] == 2300


def test_unknown_llm_role_remains_missing_and_untrusted_costs_are_zero():
    agent = EstimationAgent()
    out = {
        "resources": [{"role": "Unicorn Strategist", "person_weeks": 4, "hourly_rate": 999999}],
        "duration_weeks": 4,
        "vendor_cost": 1000000,
        "infrastructure_cost": 2000000,
        "contingency_pct": 99,
        "assumptions": [],
        "missing_rates": [],
    }
    evidence = _evidence("apexbank_rate_card_docx.txt", "04_Service_Catalog_and_Rate_Card.docx")

    result = agent.post(out, {"approved_rates": parse_rates([evidence]), "vendor_evidence": []})

    assert result["resources"][0]["hourly_rate"] is None
    assert result["missing_rates"] == ["Unicorn Strategist"]
    assert result["vendor_cost"] == result["infrastructure_cost"] == 0
    assert result["contingency_pct"] == 15
    assert "NOT ESTIMATED: vendor/infrastructure cost" in result["assumptions"]


def test_user_provided_rate_override_is_applied_and_attributed():
    out = {
        "resources": [{"role": "Cloud Architect", "person_weeks": 2, "hourly_rate": None}],
        "duration_weeks": 4,
        "vendor_cost": 0,
        "infrastructure_cost": 0,
        "assumptions": [],
    }

    result = EstimationAgent().post(out, {
        "approved_rates": {},
        "vendor_evidence": [],
        "rate_overrides": {"Cloud Architect": {"rate": 250, "currency": "USD"}},
    })

    assert result["resources"][0]["hourly_rate"] == 250
    assert result["resources"][0]["currency"] == "USD"
    assert result["resources"][0]["rate_source"] == "user-provided"
    assert result["missing_rates"] == []
    assert any("Cloud Architect" in assumption for assumption in result["assumptions"])


def test_real_estimation_fixture_does_not_trust_llm_vendor_or_contingency_values():
    agent = EstimationAgent()
    out = json.loads((FIXTURES / "apexbank_estimation_output.json").read_text(encoding="utf-8"))
    rates = parse_rates([_evidence("apexbank_rate_card_xlsx.txt", "07_WBS_Resource_Cost_Analysis.xlsx")])

    result = agent.post(copy.deepcopy(out), {"approved_rates": rates, "vendor_evidence": []})

    assert result["resources"][0]["hourly_rate"] == 1850
    assert result["resources"][0]["currency"] == "INR"
    assert result["resources"][-1]["role"] == "Engagement Manager"
    assert result["resources"][-1]["hourly_rate"] == 2300
    assert "Project Manager" in result["resources"][-1]["requested_role"]
    assert result["vendor_cost"] == result["infrastructure_cost"] == 0
    assert result["contingency_pct"] == 15


def test_vendor_and_infrastructure_costs_only_come_from_vendor_evidence():
    vendor = {
        "doc_type": "vendor",
        "source": "07_WBS_Resource_Cost_Analysis.xlsx",
        "doc_id": "vendor-card",
        "project_id": "project-a",
        "text": (FIXTURES / "apexbank_vendor_costs_xlsx.txt").read_text(encoding="utf-8"),
    }

    costs = parse_vendor_costs([vendor])

    assert costs == {
        "vendor_cost": 300000,
        "infrastructure_cost": 420000,
        "currency": "INR",
        "sources": ["07_WBS_Resource_Cost_Analysis.xlsx"],
    }


def test_cost_outputs_include_currency_and_refuse_mixed_currency_totals(tmp_path):
    estimate = {
        "resources": [
            {"role": "Data Engineer", "person_weeks": 1, "hourly_rate": 1800, "currency": "INR",
             "rate_source": "rate-card.docx"},
            {"role": "USD Analyst", "person_weeks": 1, "hourly_rate": 100, "currency": "USD"},
        ],
        "vendor_cost": 0, "infrastructure_cost": 0, "contingency_pct": 15,
        "assumptions": [],
    }
    state = {
        "estimation": estimate,
        "rfp": {"project_name": "ApexBank", "customer_name": "ApexBank"},
        "proposal": {"sections": {"Executive Summary": "Summary"}},
    }

    cost = compute_cost(estimate)
    assert cost["currency"] == "MIXED"
    assert cost["final_cost"] is None
    cost_path = generate_cost_xlsx(state, tmp_path)
    resource_path = generate_resource_xlsx(state, tmp_path)
    ppt_path = generate_proposal_ppt(state, tmp_path)

    from openpyxl import load_workbook
    cost_workbook = load_workbook(cost_path, data_only=True)
    resource_workbook = load_workbook(resource_path, data_only=True)
    assert "Currency" in [cell.value for cell in cost_workbook["Labour"][1]]
    assert "Currency" in [cell.value for cell in cost_workbook["Summary"][1]]
    assert "Currency" in [cell.value for cell in resource_workbook["Resources"][1]]
    from pptx import Presentation
    slide_text = "\n".join(shape.text for slide in Presentation(ppt_path).slides for shape in slide.shapes if shape.has_text_frame)
    assert "INR" in slide_text and "USD" in slide_text and "NOT AGGREGATED" in slide_text


def test_customer_proposal_hides_internal_missing_rate_warnings(tmp_path):
    estimate = {
        "resources": [{"role": "Unpriced role", "person_weeks": 2, "hourly_rate": None, "currency": None}],
        "vendor_cost": 0, "infrastructure_cost": 0, "contingency_pct": 15,
        "assumptions": ["MISSING RATES (cost for these roles is 0 until provided)"],
    }
    state = {
        "estimation": estimate,
        "rfp": {"project_name": "ApexBank", "customer_name": "ApexBank"},
        "proposal": {"sections": {}},
    }

    ppt_path = generate_proposal_ppt(state, tmp_path)

    from pptx import Presentation
    slide_text = "\n".join(
        shape.text for slide in Presentation(ppt_path).slides for shape in slide.shapes if shape.has_text_frame
    )
    assert "PRELIMINARY - incomplete" in slide_text
    assert "Rate missing for" not in slide_text


def test_dedicated_rate_query_returns_all_selected_rate_chunks(monkeypatch):
    from app import search
    from app.vectorstore import COMPANY, LocalStore

    store = LocalStore()
    store.add(COMPANY, [
        {"id": f"rate-{i}", "project_id": "selected", "doc_type": "rate", "text": "rate evidence", "source": f"{i}.docx"}
        for i in range(7)
    ] + [
        {"id": "client", "project_id": "selected", "doc_type": "client_requirement", "text": "rate request", "source": "rfp.docx"},
        {"id": "other-project", "project_id": "other", "doc_type": "rate", "text": "rate evidence", "source": "other.docx"},
    ])
    monkeypatch.setattr(search, "get_store", lambda: store)

    rows = search.search_by_doc_type("rate", project_ids=["selected"])

    assert len(rows) == 7
    assert all(row["doc_type"] == "rate" and row["project_id"] == "selected" for row in rows)
