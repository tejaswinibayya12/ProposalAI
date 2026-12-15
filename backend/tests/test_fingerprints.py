from app.deliverables import AGENT_DEPS, AGENT_ORDER, agent_fingerprint


def _fingerprints(state):
    results = {}
    for agent in AGENT_ORDER:
        results[agent] = agent_fingerprint(agent, state, results)
    return results


def test_kb_changes_invalidate_retrieval_and_all_downstream_but_not_rfp():
    state = {
        "uploaded_documents": [{"source": "rfp.docx", "text": "Requirement A"}],
        "rfp": {"requirements": [{"id": "REQ-001", "description": "Requirement A"}]},
        "retrieval": {"evidence": [{"chunk_id": "chunk-a"}]},
        "knowledge_base_project_ids": ["reference-a"],
        "knowledge_base_updated_at": "2026-01-01",
    }
    initial = _fingerprints(state)
    updated = _fingerprints({**state, "knowledge_base_updated_at": "2026-01-02"})

    assert initial["rfp"] == updated["rfp"]
    assert initial["retrieval"] != updated["retrieval"]
    assert initial["mapping"] != updated["mapping"]
    assert "retrieval" in AGENT_DEPS["mapping"]


def test_only_instruction_sensitive_agents_fingerprint_instructions():
    state = {
        "uploaded_documents": [],
        "rfp": {"requirements": []},
        "retrieval": {"evidence": []},
        "requirement_mapping": {"items": []},
        "gap_analysis": {"gaps": []},
        "solution_architecture": {"components": []},
        "estimation": {"resources": []},
        "wbs": {"phases": []},
    }
    before = _fingerprints({**state, "generation_instructions": "Short proposal"})
    after = _fingerprints({**state, "generation_instructions": "Detailed proposal"})

    assert before["rfp"] == after["rfp"]
    assert before["retrieval"] == after["retrieval"]
    assert before["solution"] != after["solution"]
    assert before["estimation"] != after["estimation"]
    assert before["wbs"] != after["wbs"]
    assert before["proposal"] != after["proposal"]
