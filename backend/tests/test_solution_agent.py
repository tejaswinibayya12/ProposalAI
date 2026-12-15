import json
from pathlib import Path

from app.agents.implementations.solution_agent import SolutionAgent


FIXTURES = Path(__file__).parent / "fixtures"


def test_unsupported_apexbank_technologies_are_sanitized():
    architecture = json.loads((FIXTURES / "apexbank_solution_architecture.json").read_text(encoding="utf-8"))
    inp = {
        "rfp_text": (
            "Build a secure cloud lakehouse with raw, validated, curated and feature-serving layers. "
            "Implement data quality, reconciliation, lineage, freshness monitoring and secure APIs."
        ),
        "evidence": [
            {"text": "Data engineering and cloud data platforms. Enterprise application development. "
                     "Business intelligence and analytics. API integration and modernization.",
             "doc_type": "capability"}
        ],
    }

    sanitized = SolutionAgent().post(architecture, inp)

    technologies = [component["technology"] for component in sanitized["components"]]
    assert all("aws" not in technology.lower() for technology in technologies)
    assert all(technology == "To be confirmed" for technology in technologies if technology != "API Gateway")
    assert "API Gateway" not in sanitized["technologies"]
    assert any("AWS Lake Formation" in note for note in sanitized["assumptions"])
    assert sanitized["technologies"] == sorted(set(
        technology for technology in technologies if technology != "To be confirmed"
    ))
