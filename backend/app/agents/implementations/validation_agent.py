import re
from collections import Counter
from ..base import BaseAgent
from ..schemas import ValidationOut
from ...costing import HOURS_PER_WEEK, compute_cost
from ... import responses
from ...rates import parse_vendor_costs


class ValidationAgent(BaseAgent):
    """Deterministic validation: only checks the analysis steps present in state."""
    name, definition, state_key, Out = "validation", "validation.md", "validation_results", ValidationOut
    uses_llm = False

    def build_input(self, state): return {"state": state}

    def demo(self, inp):
        s, checks = inp["state"], []
        C = lambda n, ok, d="": checks.append({"name": n, "passed": bool(ok), "detail": d})
        if "rfp" in s:
            ids = [r["id"] for r in s["rfp"]["requirements"]]
            C("Requirements extracted", ids, f"{len(ids)} requirements extracted." if ids else "No requirements were extracted from the RFP.")
            duplicate_ids = [str(key) for key, count in Counter(ids).items() if count > 1]
            C("Requirement IDs unique", not duplicate_ids, f"Duplicate requirement IDs: {', '.join(duplicate_ids)}." if duplicate_ids else "")
            missing_sources = [r["id"] for r in s["rfp"]["requirements"] if not r.get("source_document")]
            C("Requirements have source reference", not missing_sources, f"Missing source document: {', '.join(missing_sources)}." if missing_sources else "")
        if "requirement_mapping" in s:
            items, ids = s["requirement_mapping"]["items"], {r["id"] for r in s["rfp"]["requirements"]}
            mapped_ids = {i["requirement_id"] for i in items}
            missing = sorted(ids - mapped_ids)
            extra = sorted(mapped_ids - ids)
            mapping_details = []
            if missing: mapping_details.append(f"Missing mappings: {', '.join(missing)}")
            if extra: mapping_details.append(f"Mappings for unknown requirements: {', '.join(extra)}")
            C("Every requirement mapped", mapped_ids == ids, "; ".join(mapping_details))
            bad = [i["requirement_id"] for i in items if i["status"] in ("MATCHED", "PARTIALLY_MATCHED") and not i["evidence_sources"]]
            C("Matched requirements cite evidence", not bad, f"Missing evidence citations: {', '.join(bad)}." if bad else "")
        if "responses" in s:
            items, ids = s["responses"]["items"], [r["id"] for r in s["rfp"]["requirements"]]
            response_ids = [i["requirement_id"] for i in items]
            missing, extra = sorted(set(ids) - set(response_ids)), sorted(set(response_ids) - set(ids))
            duplicates = [key for key, count in Counter(response_ids).items() if count > 1]
            response_details = []
            if missing: response_details.append(f"Missing responses: {', '.join(missing)}")
            if extra: response_details.append(f"Responses for unknown requirements: {', '.join(extra)}")
            if duplicates: response_details.append(f"Duplicate responses: {', '.join(duplicates)}")
            if response_ids != ids and not response_details:
                response_details.append(f"Response order differs from requirement order: {', '.join(response_ids)}")
            C("Every requirement has a draft response", response_ids == ids, "; ".join(response_details))
            bad = [i["requirement_id"] for i in items
                   if not i["needs_input"] and i["mapping_status"] != "NOT_APPLICABLE" and not i["evidence"]]
            C("Answered responses cite evidence", not bad, f"Missing evidence citations: {', '.join(bad)}." if bad else "")
            not_applicable = [i for i in items if i["mapping_status"] == "NOT_APPLICABLE"]
            na_bad = [i["requirement_id"] for i in not_applicable
                      if i["needs_input"] or i["evidence"] or i["response"] != responses.NOT_APPLICABLE_ACK]
            C("Not-applicable constraints have neutral responses", not na_bad, f"Invalid not-applicable responses: {', '.join(na_bad)}." if na_bad else "")
            unsup = [i["requirement_id"] for i in items if i["mapping_status"] in ("UNSUPPORTED", "CLARIFICATION_REQUIRED") and not i["needs_input"]]
            C("No capability claimed for unsupported requirements", not unsup, f"Unsupported requirements not marked as needing input: {', '.join(unsup)}." if unsup else "")
        if "estimation" in s:
            estimation = s["estimation"]
            c = compute_cost(estimation)
            raw_vendor = parse_vendor_costs(estimation.get("vendor_cost_evidence", []))
            expected_labor = round(sum(
                round(float(resource.get("person_weeks", 0)) * HOURS_PER_WEEK * float(resource["hourly_rate"]), 2)
                for resource in estimation.get("resources", []) if resource.get("hourly_rate") is not None
            ), 2)
            amounts_match = (
                abs(c["labor_cost"] - expected_labor) < 0.01 if c["labor_cost"] is not None else expected_labor == 0
            ) and abs(c["vendor_cost"] - raw_vendor["vendor_cost"]) < 0.01 \
                and abs(c["infrastructure_cost"] - raw_vendor["infrastructure_cost"]) < 0.01
            if c["currency_consistent"]:
                expected_final = round(
                    (expected_labor + raw_vendor["vendor_cost"] + raw_vendor["infrastructure_cost"])
                    * (1 + float(estimation.get("contingency_pct", 15)) / 100),
                    2,
                )
                amounts_match = amounts_match and c["final_cost"] is not None and abs(c["final_cost"] - expected_final) < 0.05
            else:
                amounts_match = amounts_match and c["final_cost"] is None
            cost_detail = (
                f"Labor: computed {c['labor_cost']}, recomputed {expected_labor}; "
                f"vendor: recorded {c['vendor_cost']}, evidence {raw_vendor['vendor_cost']}; "
                f"infrastructure: recorded {c['infrastructure_cost']}, evidence {raw_vendor['infrastructure_cost']}; "
                f"final: computed {c['final_cost']}, expected {expected_final if c['currency_consistent'] else 'not available with inconsistent currencies'}."
            )
            C("Cost arithmetic reproducible", amounts_match, cost_detail if not amounts_match else "")
            C("All role rates available", not c["missing_rates"], f"Missing rates for: {', '.join(c['missing_rates'])}." if c["missing_rates"] else "")
            missing_sources = [
                resource["role"] for resource in estimation.get("resources", [])
                if resource.get("hourly_rate") is not None and not resource.get("rate_source")
            ]
            C("Every costed role has a rate source", not missing_sources, f"Missing rate sources for: {', '.join(missing_sources)}." if missing_sources else "")
            currency_details = [f"{r['role']}: {r.get('currency') or 'not specified'}" for r in c["rows"] if not r["rate_missing"]]
            if c["vendor_cost"]: currency_details.append(f"Vendor: {estimation.get('vendor_currency') or 'not specified'}")
            if c["infrastructure_cost"]: currency_details.append(f"Infrastructure: {estimation.get('infrastructure_currency') or 'not specified'}")
            C("Cost currency is consistent", c["currency_consistent"], f"Currencies: {'; '.join(currency_details)}." if not c["currency_consistent"] else "")
        if "wbs" in s:
            tasks = [t for p in s["wbs"]["phases"] for t in p["tasks"]]
            tid = {t["id"] for t in tasks}
            duplicates = [key for key, count in Counter(t["id"] for t in tasks).items() if count > 1]
            C("WBS task IDs unique", not duplicates, f"Duplicate task IDs: {', '.join(duplicates)}." if duplicates else "")
            missing_deps = [f"{t['id']} -> {d}" for t in tasks for d in t["depends_on"] if d not in tid]
            C("WBS dependencies exist", not missing_deps, f"Unknown dependencies: {', '.join(missing_deps)}." if missing_deps else "")
            zero_effort = [t["id"] for t in tasks if t["effort_weeks"] <= 0]
            C("WBS effort positive", not zero_effort, f"Tasks with non-positive effort: {', '.join(zero_effort)}." if zero_effort else "")
            timeline = str(s.get("rfp", {}).get("timeline") or "")
            declared = re.search(r"(\d+(?:\.\d+)?)\s*(?:weeks?|wks?)\b", timeline, re.I)
            if declared:
                by_id = {task["id"]: task for task in tasks}
                ends, visiting = {}, set()

                def task_end(task_id):
                    if task_id in ends:
                        return ends[task_id]
                    if task_id in visiting or task_id not in by_id:
                        raise ValueError(f"Invalid WBS dependency graph at {task_id}.")
                    visiting.add(task_id)
                    task = by_id[task_id]
                    end = max((task_end(dep) for dep in task.get("depends_on", [])), default=0) + task["duration_weeks"]
                    visiting.remove(task_id)
                    ends[task_id] = end
                    return end

                critical_path = 0
                try:
                    if duplicates:
                        raise ValueError(f"Duplicate task IDs: {', '.join(duplicates)}.")
                    critical_path = max((task_end(task["id"]) for task in tasks), default=0)
                    within_timeline = critical_path <= float(declared.group(1))
                except ValueError as exc:
                    within_timeline = False
                    timeline_detail = f"Cannot calculate critical path: {exc} RFP timeline: {declared.group(1)} weeks."
                else:
                    timeline_detail = f"Critical path: {critical_path:g} weeks; RFP timeline: {declared.group(1)} weeks."
                C("WBS duration fits RFP timeline", within_timeline, timeline_detail)
            else:
                C("WBS duration fits RFP timeline", True, "No numeric duration was stated in the RFP.")
        if "solution_architecture" in s:
            n = {c["name"] for c in s["solution_architecture"]["components"]}
            C("Architecture has components", bool(n), "" if n else "No architecture components were supplied.")
            bad_flows = [f"{f['source']} -> {f['target']}" for f in s["solution_architecture"]["data_flows"] if f["source"] not in n or f["target"] not in n]
            C("Data flows reference known components", not bad_flows, f"Flows referencing unknown components: {', '.join(bad_flows)}." if bad_flows else "")
            source_text = " ".join(
                [str(s.get("rfp", {}).get(key) or "")
                 for key in ("timeline", "objectives", "scope", "constraints", "exclusions")]
                + [
                 *(str(item.get("description") or "") for item in s.get("rfp", {}).get("requirements", [])),
                 *(str(item.get("text") or "") for item in s.get("retrieval", {}).get("evidence", []))]
            )
            unsupported = [
                technology for technology in s["solution_architecture"].get("technologies", [])
                if not re.search(rf"(?<!\w){re.escape(technology)}(?!\w)", source_text, re.I)
            ]
            C("Architecture technologies appear in evidence", not unsupported, f"Technologies not found in the checked RFP or evidence text: {', '.join(unsupported)}." if unsupported else "")
        if "proposal" in s:
            need = ["Executive Summary", "Proposed Solution", "Timeline", "Risks"]
            missing_sections = [k for k in need if k not in s["proposal"]["sections"]]
            C("Proposal sections complete", not missing_sections, f"Missing sections: {', '.join(missing_sections)}." if missing_sections else "")
            uns = [i["requirement_id"] for i in s["requirement_mapping"]["items"] if i["status"] == "UNSUPPORTED"]
            C("Unsupported requirements disclosed in risks", not uns or bool(s["proposal"]["sections"].get("Risks")), f"Unsupported requirement IDs: {', '.join(uns)}." if uns else "")
        return {"checks": checks, "passed": all(c["passed"] for c in checks)}
