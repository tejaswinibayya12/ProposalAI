from typing import Any, TypedDict


class ProposalState(TypedDict, total=False):
    project_id: str
    knowledge_base_session_id: str
    knowledge_base_project_ids: list[str]
    knowledge_base_updated_at: str
    customer_details: dict
    uploaded_documents: list      # chunks: {text, source, page, section}
    extracted_requirements: list
    retrieval: dict               # retrieval agent output
    retrieved_evidence: list
    requirement_mapping: dict
    gap_analysis: dict
    solution_architecture: dict
    estimation: dict
    wbs: dict
    proposal: dict
    responses: dict               # draft responses (one per requirement)
    review_overrides: dict        # human edits/approvals {req_id: {edited, status, note}} merged into the response document
    rfp: dict                     # full RFP agent output
    generation_instructions: str
    selected_deliverables: list
    generated_artifacts: list
    validation_results: dict
    approval_status: str
    execution_logs: list
    errors: list
    plan: list                    # ordered internal agents
    completed: list               # agents already run (shared/reused results)
    prepare_responses_only: bool
    fatal: bool
    approved_assumptions: list
