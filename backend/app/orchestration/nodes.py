from pathlib import Path
from ..agents.registry import AGENTS
from ..deliverables import AGENT_LABELS, DELIVERABLES, agent_fingerprint
from ..generators.registry import GENERATORS
from ..costing import compute_cost, estimation_fingerprint
from .. import events
from . import checkpoints

OUT_ROOT = None  # set by service


def make_agent_node(name):
    def node(state):
        pid = state["project_id"]
        events.emit(pid, "agent_started", agent=name, label=AGENT_LABELS[name])
        try:
            agent = AGENTS[name]()
            out, log = agent.run(state)
        except Exception as e:
            events.emit(pid, "agent_failed", agent=name, label=AGENT_LABELS[name], error=str(e))
            return {"errors": state.get("errors", []) + [{"agent": name, "error": str(e)}], "fatal": True}
        fingerprints = dict(state.get("agent_fingerprints", {}))
        fingerprints[name] = agent_fingerprint(name, state, fingerprints)
        completed = [agent_name for agent_name in state.get("completed", []) if agent_name != name]
        completed.append(name)
        upd = {agent.state_key: out, "completed": completed, "agent_fingerprints": fingerprints,
               "execution_logs": state.get("execution_logs", []) + [log]}
        if name == "retrieval":
            upd["retrieved_evidence"] = out["evidence"]
        if name == "rfp":
            upd["extracted_requirements"] = out["requirements"]
            upd["customer_details"] = {"name": out["customer_name"], "background": out["customer_background"]}
        checkpoints.save(pid, {**state, **upd})
        events.emit(pid, "agent_completed", agent=name, label=AGENT_LABELS[name], mode=log["mode"], seconds=log["seconds"])
        return upd
    return node


def _validation_label(state):
    v = state.get("validation_results")
    return "not_run" if not v else ("passed" if v["passed"] else "issues_found")


def generate_node(state):
    """Runs ONLY the generators for the selected deliverables."""
    pid = state["project_id"]
    est = state.get("estimation")
    approved_fingerprint = (state.get("approval") or {}).get("fingerprint")
    if est and compute_cost(est)["missing_rates"] and approved_fingerprint != estimation_fingerprint(est) and \
            any("estimation" in DELIVERABLES[d]["needs"] for d in state["selected_deliverables"]):
        missing_rates = compute_cost(est)["missing_rates"]
        events.emit(pid, "approval_required", reason="Rates are missing for: " + ", ".join(missing_rates),
                    missing_rates=missing_rates)
        checkpoints.save(pid, {**state, "approval_status": "pending"})
        return {"approval_status": "pending"}
    out_dir = Path(OUT_ROOT) / pid
    out_dir.mkdir(parents=True, exist_ok=True)
    artifacts = [a for a in state.get("generated_artifacts", []) if a["deliverable"] not in state["selected_deliverables"]]
    for d in state["selected_deliverables"]:
        events.emit(pid, "generating", deliverable=d, label=DELIVERABLES[d]["label"])
        try:
            if d == "validation_report" and not state.get("validation_results"):
                raise RuntimeError("Validation did not run")
            p = GENERATORS[d](state, out_dir)
            art = {"deliverable": d, "label": DELIVERABLES[d]["label"], "filename": p.name, "file_path": str(p),
                   "status": "generated", "validation_status": _validation_label(state)}
        except Exception as e:
            art = {"deliverable": d, "label": DELIVERABLES[d]["label"], "filename": "", "file_path": "", "status": "failed",
                   "validation_status": "not_run", "error": str(e)}
        artifacts.append(art)
        events.emit(pid, "deliverable_done", **art)
    checkpoints.save(pid, {**state, "generated_artifacts": artifacts})
    return {"generated_artifacts": artifacts}
