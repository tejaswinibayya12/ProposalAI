"""Deliverable registry + dependency resolution (pure Python, no LLM)."""
AGENT_ORDER = ["rfp", "retrieval", "mapping", "gap", "responses", "solution", "estimation", "wbs", "proposal"]
AGENT_LABELS = {
    "rfp": "RFP Understanding", "retrieval": "Knowledge Retrieval", "mapping": "Requirement Mapping",
    "gap": "Gap Analysis", "responses": "Response Drafting", "solution": "Solution Architect", "estimation": "Estimation",
    "wbs": "WBS Generator", "proposal": "Proposal Generation", "validation": "Validation"}

AGENT_DEPS = {
    "rfp": [],
    "retrieval": ["rfp"],
    "mapping": ["rfp", "retrieval"],
    "gap": ["rfp", "mapping"],
    "responses": ["rfp", "retrieval", "mapping"],
    "solution": ["rfp", "retrieval", "mapping"],
    "estimation": ["rfp", "solution"],
    "wbs": ["rfp", "solution", "estimation"],
    "proposal": ["rfp", "mapping", "gap", "solution", "estimation", "wbs"],
    "validation": ["rfp", "retrieval", "mapping", "gap", "responses", "solution", "estimation", "wbs", "proposal"],
}

_AGENT_INPUTS = {
    "rfp": ["uploaded_documents"],
    "retrieval": ["rfp", "knowledge_base_project_ids", "knowledge_base_updated_at", "selected_reference_project_id"],
    "mapping": ["rfp", "retrieval"],
    "gap": ["rfp", "requirement_mapping"],
    "responses": ["rfp", "retrieval", "requirement_mapping", "review_overrides"],
    "solution": ["rfp", "retrieval", "requirement_mapping", "generation_instructions"],
    "estimation": ["rfp", "solution_architecture", "knowledge_base_project_ids", "knowledge_base_updated_at",
                   "selected_reference_project_id", "rate_overrides", "generation_instructions"],
    "wbs": ["rfp", "solution_architecture", "estimation", "generation_instructions"],
    "proposal": ["rfp", "requirement_mapping", "gap_analysis", "solution_architecture", "estimation", "wbs",
                 "generation_instructions", "approved_assumptions"],
    "validation": ["rfp", "requirement_mapping", "gap_analysis", "responses", "solution_architecture", "estimation",
                   "wbs", "proposal"],
}
AGENT_OUTPUT_KEYS = {
    "rfp": "rfp", "retrieval": "retrieval", "mapping": "requirement_mapping", "gap": "gap_analysis",
    "responses": "responses", "solution": "solution_architecture", "estimation": "estimation",
    "wbs": "wbs", "proposal": "proposal", "validation": "validation_results",
}


def agent_fingerprint(agent: str, state: dict, fingerprints: dict | None = None) -> str:
    import hashlib
    import json

    fingerprints = fingerprints or state.get("agent_fingerprints", {})
    payload = {
        "agent": agent,
        "upstream": {dependency: fingerprints.get(dependency) for dependency in AGENT_DEPS[agent]},
        "inputs": {key: state.get(key) for key in _AGENT_INPUTS[agent]},
    }
    encoded = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


_BASE = ["rfp", "retrieval", "mapping"]
DELIVERABLES = {
    "rfp_report": {"label": "RFP Analysis Report", "desc": "Structured summary of customer, scope and requirements.", "needs": ["rfp"], "ext": "docx"},
    "mapping_report": {"label": "Requirement-to-Capability Mapping", "desc": "Each requirement mapped to company evidence.", "needs": _BASE, "ext": "xlsx"},
    "rfp_responses": {"label": "RFP Response Draft", "desc": "Evidence-backed draft answer for every requirement, with source references and human review status.", "needs": _BASE + ["responses"], "ext": "docx"},
    "gap_report": {"label": "Coverage and Gap Analysis Report", "desc": "RFP coverage summary, per-requirement status, gaps with mitigations and open questions.", "needs": _BASE + ["gap"], "ext": "docx"},
    "architecture": {"label": "Solution Architecture Diagram", "desc": "Editable draw.io architecture diagram.", "needs": _BASE + ["solution"], "ext": "drawio"},
    "wbs": {"label": "Work Breakdown Structure (WBS) Excel", "desc": "Phases, tasks, effort and dependencies.", "needs": _BASE + ["solution", "wbs"], "ext": "xlsx"},
    "resources": {"label": "Resource Allocation Sheet", "desc": "Roles, person-weeks and rates.", "needs": _BASE + ["solution", "estimation"], "ext": "xlsx"},
    "timeline": {"label": "Project Timeline", "desc": "Phase timeline derived from the WBS.", "needs": _BASE + ["solution", "wbs"], "ext": "xlsx"},
    "cost": {"label": "Cost Estimation Excel", "desc": "Deterministic labour, vendor, infrastructure and contingency costs.", "needs": _BASE + ["solution", "estimation"], "ext": "xlsx"},
    "proposal_ppt": {"label": "Technical Proposal PowerPoint", "desc": "Customer-facing technical proposal deck.", "needs": _BASE + ["gap", "solution", "estimation", "proposal"], "ext": "pptx"},
    "exec_summary": {"label": "Executive Summary", "desc": "One-to-two page executive summary.", "needs": _BASE + ["gap", "solution", "estimation", "proposal"], "ext": "docx"},
    "risk_report": {"label": "Assumptions and Risk Report", "desc": "Assumptions, risks and open questions.", "needs": _BASE + ["gap", "estimation"], "ext": "docx"},
    "validation_report": {"label": "Validation Report", "desc": "Coverage, evidence and calculation checks.", "needs": _BASE, "ext": "docx"},
}


def resolve_plan(selected: list[str]) -> dict:
    """Return the ordered internal agent plan for the selection (validation always last)."""
    unknown = [s for s in selected if s not in DELIVERABLES]
    if unknown:
        raise ValueError(f"Unknown deliverables: {unknown}")
    if not selected:
        raise ValueError("Select at least one deliverable.")
    needed = {a for s in selected for a in DELIVERABLES[s]["needs"]}
    plan = [a for a in AGENT_ORDER if a in needed] + ["validation"]
    return {"agents": plan, "labels": [AGENT_LABELS[a] for a in plan]}
