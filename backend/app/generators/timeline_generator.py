from .common import xlsx_sheets


def generate(state, out_dir):
    phases = state["wbs"]["phases"]
    tasks = {task["id"]: task for phase in phases for task in phase["tasks"]}
    schedule, visiting = {}, set()

    def task_window(task_id):
        if task_id in schedule:
            return schedule[task_id]
        if task_id in visiting:
            raise ValueError(f"WBS dependency cycle includes task {task_id}.")
        if task_id not in tasks:
            raise ValueError(f"WBS dependency references unknown task {task_id}.")
        visiting.add(task_id)
        task = tasks[task_id]
        dependencies = task.get("depends_on", [])
        start = max((task_window(dep)[1] for dep in dependencies), default=0)
        window = (start, start + float(task["duration_weeks"]))
        visiting.remove(task_id)
        schedule[task_id] = window
        return window

    rows = []
    for phase in phases:
        windows = [task_window(task["id"]) for task in phase["tasks"]]
        start = min((window[0] for window in windows), default=0)
        end = max((window[1] for window in windows), default=start)
        rows.append([phase["name"], start + 1, end, end - start])
    return xlsx_sheets(out_dir / "Project_Timeline.xlsx", {"Timeline": (["Phase", "Start Week", "End Week", "Duration (weeks)"], rows)})
