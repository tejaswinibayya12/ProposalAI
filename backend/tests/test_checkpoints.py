import json

from app.orchestration import checkpoints


def test_corrupt_checkpoint_loads_as_empty_state(tmp_path, monkeypatch):
    checkpoint = tmp_path / "project.json"
    checkpoint.write_text("{ partially written", encoding="utf-8")
    monkeypatch.setattr(checkpoints, "_p", lambda project_id: checkpoint)

    assert checkpoints.load("project") == {}


def test_checkpoint_save_replaces_atomically_and_keeps_valid_json(tmp_path, monkeypatch):
    checkpoint = tmp_path / "project.json"
    monkeypatch.setattr(checkpoints, "_p", lambda project_id: checkpoint)

    checkpoints.save("project", {"completed": ["rfp"], "value": "new"})

    assert json.loads(checkpoint.read_text(encoding="utf-8")) == {"completed": ["rfp"], "value": "new"}
    assert list(tmp_path.iterdir()) == [checkpoint]
