from ..base import BaseAgent
from ..schemas import EstimationOut
from ... import config
from ... import search
from ...rates import parse_rates, parse_vendor_costs, resolve_rate_role


class EstimationAgent(BaseAgent):
    name, definition, state_key, Out = "estimation", "estimation.md", "estimation", EstimationOut

    def build_input(self, state):
        project_ids = state.get("knowledge_base_project_ids", [])
        rate_evidence = [
            item for item in search.search_by_doc_type("rate", project_ids=project_ids)
            if item.get("doc_type") == "rate"
        ]
        for item in rate_evidence:
            item["project_name"] = state.get("knowledge_base_project_names", {}).get(item.get("project_id"), "")
        vendor_evidence = [
            item for item in search.search_by_doc_type("vendor", project_ids=project_ids)
            if item.get("doc_type") == "vendor"
        ]
        for item in vendor_evidence:
            item["project_name"] = state.get("knowledge_base_project_names", {}).get(item.get("project_id"), "")
        conflicts = []
        approved_rates = parse_rates(
            rate_evidence,
            preferred_project_id=state.get("selected_reference_project_id"),
            warnings=conflicts,
        )
        return {"components": state["solution_architecture"]["components"], "requirement_count": len(state["rfp"]["requirements"]),
                "approved_rates": approved_rates, "rate_card_roles": sorted(approved_rates),
                "rate_warnings": conflicts, "vendor_evidence": vendor_evidence,
                "vendor_costs": parse_vendor_costs(vendor_evidence),
                "rate_overrides": state.get("rate_overrides", {}),
                "approved_assumptions": state.get("approved_assumptions", [])}

    def demo(self, inp):
        n, k = len(inp["components"]), inp["requirement_count"]
        dev = round(2.0 * n + 0.25 * k, 1)
        weeks = round(max(12, 3 * n + 0.2 * k), 1)
        res = [("Project Manager", round(weeks * 0.5, 1)), ("Solution Architect", round(weeks * 0.3, 1)), ("Business Analyst", round(weeks * 0.3, 1)),
               ("Senior Developer", round(dev * 0.4, 1)), ("Developer", round(dev * 0.6, 1)), ("QA Engineer", round(dev * 0.3, 1)),
               ("DevOps Engineer", round(weeks * 0.25, 1))]
        return {"resources": [{"role": r, "person_weeks": w} for r, w in res], "duration_weeks": weeks, "vendor_cost": 0,
                "infrastructure_cost": 0, "contingency_pct": config.CONTINGENCY_PCT,
                "assumptions": ["Effort is a parametric estimate from component and requirement counts, not a bottom-up estimate.",
                                "Vendor/licence costs are taken only from vendor evidence.", "Rates taken from the approved rate card evidence."]}

    def post(self, out, inp):
        rates = dict(inp.get("approved_rates", {}))
        user_overrides = inp.get("rate_overrides") or {}
        for requested_role, override in user_overrides.items():
            role = resolve_rate_role(requested_role, rates) or requested_role.strip()
            rates[role] = {
                "rate": float(override["rate"]),
                "currency": str(override["currency"]).upper(),
                "source": "user-provided",
                "doc_id": None,
                "project_id": None,
            }
        missing = []
        for resource in out["resources"]:
            requested_role = resource["role"]
            matched_role = resolve_rate_role(requested_role, rates)
            rate = rates.get(matched_role) if matched_role else None
            resource["requested_role"] = requested_role if matched_role != requested_role else None
            resource["role"] = matched_role or requested_role
            resource["hourly_rate"] = rate["rate"] if rate else None
            resource["currency"] = rate.get("currency") if rate else None
            resource["rate_source"] = rate.get("source") if rate else None
            resource["rate_doc_id"] = rate.get("doc_id") if rate else None
            resource["rate_project_id"] = rate.get("project_id") if rate else None
            if not rate:
                missing.append(requested_role)
        out["missing_rates"] = missing
        if missing:
            out["assumptions"].append("MISSING RATES (cost for these roles is 0 until provided): " + ", ".join(missing))
        out["assumptions"].extend(inp.get("rate_warnings", []))
        out["assumptions"].extend(inp.get("approved_assumptions", []))
        if user_overrides:
            out["assumptions"].append(
                "User-provided rates applied: " + ", ".join(sorted(user_overrides, key=str.casefold))
            )
        vendor_costs = inp.get("vendor_costs") or parse_vendor_costs(inp.get("vendor_evidence", []))
        out["vendor_cost"] = vendor_costs["vendor_cost"]
        out["infrastructure_cost"] = vendor_costs["infrastructure_cost"]
        out["vendor_currency"] = vendor_costs["currency"]
        out["infrastructure_currency"] = vendor_costs["currency"]
        out["vendor_sources"] = vendor_costs["sources"]
        out["vendor_cost_evidence"] = [
            {key: item.get(key) for key in ("source", "doc_id", "project_id", "text")}
            for item in inp.get("vendor_evidence", [])
        ]
        if not vendor_costs["vendor_cost"] and not vendor_costs["infrastructure_cost"]:
            out["assumptions"].append("NOT ESTIMATED: vendor/infrastructure cost")
        else:
            out["assumptions"].append("Vendor/infrastructure costs sourced from: " + ", ".join(vendor_costs["sources"]))
        out["contingency_pct"] = config.CONTINGENCY_PCT
        return out
