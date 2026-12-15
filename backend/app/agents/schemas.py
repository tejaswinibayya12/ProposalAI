from typing import Literal, Optional
from pydantic import BaseModel, Field

Status = Literal["MATCHED", "PARTIALLY_MATCHED", "UNSUPPORTED", "CLARIFICATION_REQUIRED", "NOT_APPLICABLE"]


class Requirement(BaseModel):
    id: str
    stable_key: str = ""
    description: str
    category: Literal["Functional", "Non-Functional", "Technical", "Scope", "Constraint", "Other"] = "Other"
    priority: Literal["Mandatory", "Desirable", "Unspecified"] = "Unspecified"
    source_document: str
    page: Optional[int] = None
    section: Optional[str] = None


class RFPOut(BaseModel):
    customer_name: str = "Not stated"
    customer_background: str = ""
    project_name: str = "Not stated"
    objectives: list[str] = []
    requirements: list[Requirement] = []
    scope: list[str] = []
    exclusions: list[str] = []
    constraints: list[str] = []
    deliverables: list[str] = []
    evaluation_criteria: list[str] = []
    timeline: str = ""
    budget: str = ""


class Evidence(BaseModel):
    text: str
    source: str
    chunk_id: Optional[str] = None
    doc_id: Optional[str] = None
    project_id: Optional[str] = None
    project_name: Optional[str] = None
    display: Optional[str] = None
    section: Optional[str] = None
    page: Optional[int] = None
    doc_type: Optional[str] = None
    score: float = 0.0
    backend: str = ""


class RetrievalOut(BaseModel):
    # Provenance travels with each Evidence object, including its stable chunk ID.
    evidence: list[Evidence] = []
    by_requirement: dict[str, list[Evidence]] = {}
    queries: list[str] = []
    backend: str = ""


class MappingItem(BaseModel):
    requirement_id: str
    status: Status
    evidence_sources: list[str] = []
    evidence_labels: list[str] = []
    notes: str = ""


class MappingOut(BaseModel):
    items: list[MappingItem] = []


class Gap(BaseModel):
    type: Literal["Capability", "Technology", "Resource", "Compliance", "Delivery Risk"]
    description: str
    related_requirements: list[str] = []
    mitigation: str = ""


class GapOut(BaseModel):
    gaps: list[Gap] = []
    clarification_questions: list[str] = []


class Component(BaseModel):
    name: str
    technology: str = "To be confirmed"
    purpose: str = ""


class Flow(BaseModel):
    source: str
    target: str
    description: str = ""


class SolutionOut(BaseModel):
    components: list[Component] = []
    integrations: list[str] = []
    data_flows: list[Flow] = []
    infrastructure: list[str] = []
    technologies: list[str] = []
    assumptions: list[str] = []


class Resource(BaseModel):
    role: str
    person_weeks: float = Field(ge=0)
    hourly_rate: Optional[float] = None   # always overwritten from approved evidence by Python
    currency: Optional[str] = None
    rate_source: Optional[str] = None
    rate_doc_id: Optional[str] = None
    rate_project_id: Optional[str] = None
    requested_role: Optional[str] = None


class VendorCostEvidence(BaseModel):
    source: str = ""
    doc_id: Optional[str] = None
    project_id: Optional[str] = None
    text: str = ""


class EstimationOut(BaseModel):
    resources: list[Resource] = []
    duration_weeks: float = 0
    vendor_cost: float = 0
    infrastructure_cost: float = 0
    vendor_currency: Optional[str] = None
    infrastructure_currency: Optional[str] = None
    vendor_sources: list[str] = []
    vendor_cost_evidence: list[VendorCostEvidence] = []
    contingency_pct: float = 15
    assumptions: list[str] = []
    missing_rates: list[str] = []


class WBSTask(BaseModel):
    id: str
    name: str
    resource: str = ""
    effort_weeks: float = Field(ge=0)
    duration_weeks: float = Field(ge=0)
    depends_on: list[str] = []


class WBSPhase(BaseModel):
    id: str
    name: str
    tasks: list[WBSTask] = []


class Milestone(BaseModel):
    name: str
    after_phase: str


class WBSOut(BaseModel):
    phases: list[WBSPhase] = []
    milestones: list[Milestone] = []


class Citation(BaseModel):
    source: str
    chunk_id: Optional[str] = None
    doc_id: Optional[str] = None
    project_id: Optional[str] = None
    project_name: Optional[str] = None
    display: Optional[str] = None
    page: Optional[int] = None
    section: Optional[str] = None


class DraftResponse(BaseModel):
    requirement_id: str
    response: str
    evidence: list[Citation] = []
    mapping_status: Status = "UNSUPPORTED"
    needs_input: bool = False             # True = a human must supply / confirm the answer before it can be approved


class ResponsesOut(BaseModel):
    items: list[DraftResponse] = []


class Section(BaseModel):
    name: str
    text: str


class ProposalOut(BaseModel):
    sections: list[Section] = []


class Check(BaseModel):
    name: str
    passed: bool
    detail: str = ""


class ValidationOut(BaseModel):
    checks: list[Check] = []
    passed: bool = True
