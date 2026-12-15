from app import llm, search
from app.agents.base import BaseAgent
from app.agents.implementations.retrieval_agent import FIXED, RetrievalAgent
from app.agents.implementations.mapping_agent import MappingAgent
from app.agents.implementations.rfp_agent import RFPAgent
from app.agents.implementations.response_agent import ResponseAgent
from pydantic import BaseModel
import pytest


def test_retrieval_queries_and_groups_every_requirement(monkeypatch):
    requirements = [{"id": f"REQ-{i:03d}", "description": f"Requirement number {i}"} for i in range(1, 32)]
    calls = []

    def fake_search_many(queries, index, project_ids=None, top=5):
        calls.append((queries, index, project_ids, top))
        return [[{
            "chunk_id": f"chunk-{index}", "source": f"{index}.docx", "text": f"evidence {index}",
            "project_id": "ref-1", "score": float(len(queries) - index), "backend": "test",
        }] for index, _ in enumerate(queries)]

    monkeypatch.setattr(search, "search_many", fake_search_many)
    agent = RetrievalAgent()
    result = agent.demo({
        "knowledge_base_project_ids": ["ref-1"],
        "knowledge_base_project_names": {"ref-1": "Reference"},
        "requirements": requirements,
    })

    assert len(calls[0][0]) == len(FIXED) + len(requirements)
    assert result["queries"][-len(requirements):] == [r["description"][:200] for r in requirements]
    assert set(result["by_requirement"]) == {r["id"] for r in requirements}
    assert result["by_requirement"]["REQ-031"][0]["chunk_id"] == f"chunk-{len(FIXED) + 30}"


def test_search_many_batches_embeddings_once_for_all_queries(monkeypatch):
    class Store:
        uses_embeddings = True

        def search(self, index, query, qvec, top, project_id, project_ids):
            return [query, qvec]

    store = Store()
    embed_calls = []
    monkeypatch.setattr(search, "get_store", lambda: store)
    monkeypatch.setattr(llm, "embed", lambda texts: embed_calls.append(texts) or [[i] for i, _ in enumerate(texts)])

    results = search.search_many(["one", "two", "three"], "company-knowledge-index", project_ids=["ref"])

    assert embed_calls == [["one", "two", "three"]]
    assert [result[0] for result in results] == ["one", "two", "three"]
    assert [result[1] for result in results] == [[0], [1], [2]]


def test_mapping_and_response_inputs_use_requirement_specific_evidence():
    state = {
        "rfp": {"customer_name": "ApexBank", "requirements": [
            {"id": "REQ-001", "description": "First", "category": "Technical", "priority": "Mandatory"},
            {"id": "REQ-002", "description": "Second", "category": "Functional", "priority": "Mandatory"},
        ]},
        "retrieval": {
            "evidence": [
                {"chunk_id": "chunk-a", "text": "first evidence", "doc_type": "capability"},
                {"chunk_id": "chunk-b", "text": "second evidence", "doc_type": "capability"},
            ],
            "by_requirement": {
                "REQ-001": [{"chunk_id": "chunk-a", "text": "first evidence", "doc_type": "capability"}],
                "REQ-002": [{"chunk_id": "chunk-b", "text": "second evidence", "doc_type": "capability"}],
            },
        },
        "requirement_mapping": {"items": [
            {"requirement_id": "REQ-001", "status": "MATCHED"},
            {"requirement_id": "REQ-002", "status": "MATCHED"},
        ]},
    }

    mapping = MappingAgent().build_input(state)
    responses = ResponseAgent().build_input(state)

    assert [item["chunk_id"] for item in mapping["requirements"][0]["evidence"]] == ["chunk-a"]
    assert [item["chunk_id"] for item in mapping["requirements"][1]["evidence"]] == ["chunk-b"]
    assert [item["chunk_id"] for item in responses["requirements"][0]["evidence"]] == ["chunk-a"]
    assert [item["chunk_id"] for item in responses["requirements"][1]["evidence"]] == ["chunk-b"]
    assert "evidence" not in mapping and "evidence" not in responses


def test_base_agent_rejects_oversized_json_instead_of_truncating_it():
    class Output(BaseModel):
        result: str

    class LargeAgent(BaseAgent):
        name, definition, state_key, Out = "large", "", "result", Output

        def build_input(self, state):
            return {"text": "x" * 70000}

    agent = object.__new__(LargeAgent)
    agent.instructions, agent.tools = "", {}

    with pytest.raises(ValueError, match="input exceeds"):
        agent.run({})


def test_base_agent_repairs_schema_failure_instead_of_retrying_identical_prompt(monkeypatch):
    class Output(BaseModel):
        result: str

    class RepairAgent(BaseAgent):
        name, definition, state_key, Out = "repair", "", "result", Output

        def build_input(self, state):
            return {"request": "value"}

    prompts = []
    responses = iter([{}, {"result": "valid"}])
    monkeypatch.setattr(llm, "structured", lambda system, user, schema: prompts.append(user) or next(responses))
    agent = object.__new__(RepairAgent)
    agent.instructions, agent.tools = "", {}

    output, _ = agent.run({})

    assert output == {"result": "valid"}
    assert len(prompts) == 2 and "schema validation" in prompts[1]


def test_mapping_input_is_batched_at_ten_requirements():
    batches = MappingAgent()._batch_inputs({
        "requirements": [{"id": f"REQ-{i:03d}", "evidence": []} for i in range(23)],
    })

    assert [len(batch["requirements"]) for batch in batches] == [10, 10, 3]


def test_rfp_section_batches_merge_and_deduplicate_requirements(monkeypatch):
    from app import llm

    monkeypatch.setattr(llm, "structured", lambda *args: (_ for _ in ()).throw(llm.DemoMode()))
    chunks = [
        {"source": "rfp.docx", "section": f"Section {i}", "page": i,
         "text": f"The vendor shall satisfy requirement {i} with data controls. " + ("context " * 70)}
        for i in range(150)
    ]

    output, _ = RFPAgent().run({"uploaded_documents": chunks})

    assert len(output["requirements"]) == 150
    assert len({requirement["id"] for requirement in output["requirements"]}) == 150
