from ..deliverables import AGENT_ORDER
from .nodes import make_agent_node, generate_node
from .routing import next_step, END

AGENT_NODES = AGENT_ORDER + ["validation"]


def build_graph():
    from langgraph.graph import StateGraph, END as LG_END
    from .state import ProposalState
    g = StateGraph(ProposalState)
    g.add_node("router", lambda s: {})
    for a in AGENT_NODES:
        g.add_node(a, make_agent_node(a))
        g.add_edge(a, "router")
    g.add_node("generate", generate_node)
    g.add_conditional_edges("router", next_step, {**{a: a for a in AGENT_NODES}, "generate": "generate", END: LG_END})
    g.add_edge("generate", LG_END)
    g.set_entry_point("router")
    return g.compile()


def run(state: dict) -> dict:
    """Execute the conditional workflow with LangGraph (sequential fallback if langgraph is unavailable)."""
    try:
        return build_graph().invoke(state, {"recursion_limit": 60})
    except ImportError:
        while True:
            step = next_step(state)
            if step == END:
                return state
            if step == "generate":
                return {**state, **generate_node(state)}
            state = {**state, **make_agent_node(step)(state)}
