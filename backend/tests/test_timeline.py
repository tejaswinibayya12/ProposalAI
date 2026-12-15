from app.generators.timeline_generator import generate
from openpyxl import load_workbook


def test_timeline_schedules_parallel_tasks_and_respects_dependencies(tmp_path):
    state = {"wbs": {"phases": [
        {"name": "Design", "tasks": [
            {"id": "a", "duration_weeks": 2, "depends_on": []},
            {"id": "b", "duration_weeks": 5, "depends_on": []},
        ]},
        {"name": "Build", "tasks": [
            {"id": "c", "duration_weeks": 2, "depends_on": ["a"]},
            {"id": "d", "duration_weeks": 3, "depends_on": []},
        ]},
    ]}}

    path = generate(state, tmp_path)
    sheet = load_workbook(path, data_only=True)["Timeline"]

    assert list(sheet.iter_rows(min_row=2, values_only=True)) == [
        ("Design", 1, 5, 5),
        ("Build", 1, 4, 4),
    ]
