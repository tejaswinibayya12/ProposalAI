from .common import xlsx_sheets


def generate(state, out_dir):
    rows = []
    for ph in state["wbs"]["phases"]:
        rows.append([ph["id"], ph["name"], "Phase", "", sum(t["effort_weeks"] for t in ph["tasks"]), "", ""])
        for t in ph["tasks"]:
            rows.append([t["id"], t["name"], "Task", t.get("resource", ""), t["effort_weeks"], t["duration_weeks"], ", ".join(t.get("depends_on", []))])
    ms = [[m["name"], m["after_phase"]] for m in state["wbs"].get("milestones", [])]
    return xlsx_sheets(out_dir / "WBS.xlsx", {
        "WBS": (["ID", "Name", "Level", "Resource", "Effort (person-weeks)", "Duration (weeks)", "Depends On"], rows),
        "Milestones": (["Milestone", "After Phase"], ms)})
