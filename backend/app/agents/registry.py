from .implementations.rfp_agent import RFPAgent
from .implementations.retrieval_agent import RetrievalAgent
from .implementations.mapping_agent import MappingAgent
from .implementations.gap_agent import GapAgent
from .implementations.solution_agent import SolutionAgent
from .implementations.estimation_agent import EstimationAgent
from .implementations.wbs_agent import WBSAgent
from .implementations.proposal_agent import ProposalAgent
from .implementations.response_agent import ResponseAgent
from .implementations.validation_agent import ValidationAgent

AGENTS = {c.name: c for c in (RFPAgent, RetrievalAgent, MappingAgent, GapAgent, SolutionAgent, EstimationAgent, WBSAgent, ProposalAgent, ResponseAgent, ValidationAgent)}
