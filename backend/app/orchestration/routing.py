"""Conditional routing: pick the next pending agent from the plan, skipping completed ones."""
END = "__end__"


def next_step(state: dict) -> str:
    if state.get("errors") and state.get("fatal"):
        return END
    done = set(state.get("completed", []))
    for agent in state.get("plan", []):
        if agent not in done:
            return agent
    return END if state.get("prepare_responses_only") else "generate"


def after_generate(state: dict) -> str:
    return END
