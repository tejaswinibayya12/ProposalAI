"""pgvector backend tests. Pure Python: a fake connection pool records the SQL, so no Postgres is needed.
The optional integration test at the bottom runs against a REAL Postgres when PG_TEST_DSN is set (use a throwaway database:
it creates / drops the three index tables)."""
import os
from unittest import mock
import pytest
from app import config, vectorstore as vs
from app.vectorstore import PgVectorStore, COMPANY, CUSTOMER, or_tsquery, rrf_merge, vec_literal


class FakeCursor:
    def __init__(self, rows=None, log=None): self.rows, self.log = rows or [], log
    def fetchall(self): return self.rows
    def fetchone(self): return self.rows[0] if self.rows else None
    def executemany(self, sql, params): self.log.append((sql, list(params)))
    def __enter__(self): return self
    def __exit__(self, *a): return False


class FakeConn:
    def __init__(self, log, results): self.log, self.results = log, results
    def execute(self, sql, params=None):
        self.log.append((sql, params))
        if "set_config" in sql or "CREATE" in sql or "DROP" in sql or "DELETE" in sql: return FakeCursor()
        return FakeCursor(self.results.pop(0) if self.results else [])
    def cursor(self): return FakeCursor(log=self.log)
    def __enter__(self): return self
    def __exit__(self, *a): return False


class FakePool:
    def __init__(self, results=None): self.log, self.results = [], list(results or [])
    def connection(self): return FakeConn(self.log, self.results)


def _store(results=None):
    pool = FakePool(results); return PgVectorStore(pool=pool), pool


def test_or_tsquery_is_or_of_safe_tokens():
    assert or_tsquery("The vendor must support SSO, single-sign-on & 99.9% uptime!") == "the | vendor | must | support | sso | single | sign | uptime"
    assert or_tsquery("a b") == ""                                        # nothing usable -> keyword leg is skipped
    assert "'" not in or_tsquery("x'; DROP TABLE users;--") and ";" not in or_tsquery("x'; DROP TABLE users;--")
    assert len(or_tsquery(" ".join(f"word{i}" for i in range(100))).split(" | ")) == 32
    assert or_tsquery("AI ML BI") == "ai | ml | bi"


def test_vec_literal():
    assert vec_literal([1, 0.5, -2.25]) == "[1,0.5,-2.25]"


def test_rrf_prefers_rows_found_by_both_rankings():
    a, b, c = ("a",), ("b",), ("c",)
    merged = rrf_merge([[a, b], [c, b]], top=3)
    assert [r[0] for _, r in merged][0] == "b"                           # b is 2nd in both lists, beats a and c (1st in one list each)
    assert len(rrf_merge([[a, b, c]], top=2)) == 2


def test_unknown_index_is_rejected_so_table_names_cannot_be_injected():
    s, _ = _store()
    with pytest.raises(ValueError):
        s.search("users; DROP TABLE x", "q", None, 5)


def test_add_sanitises_nul_checks_dimensions_and_upserts():
    s, pool = _store()
    with mock.patch.object(config, "EMBED_DIMS", 3):
        s.add(COMPANY, [{"id": "1", "doc_id": "d", "text": "he\x00llo", "source": "a\x00.pdf", "page": 2, "embedding": [0.1, 0.2, 0.3]},
                        {"id": "2", "text": "no vector", "source": "b.pdf"}])
        sql, params = pool.log[-1]
        assert "ON CONFLICT (id) DO UPDATE" in sql and "company_knowledge_index" in sql
        assert params[0][3] == "hello" and params[0][4] == "a.pdf" and params[0][9] == "[0.1,0.2,0.3]"
        assert params[1][9] is None                                      # keyword-only row (embeddings off)
        with pytest.raises(ValueError):
            s.add(COMPANY, [{"id": "3", "text": "x", "source": "s", "embedding": [0.1, 0.2]}])


def test_delete_requires_a_target():
    s, pool = _store()
    with pytest.raises(ValueError):
        s.delete(COMPANY)
    s.delete(CUSTOMER, project_id="p1")
    assert pool.log[-1] == ("DELETE FROM customer_rfp_index WHERE project_id = %s", ("p1",))


def test_hybrid_search_merges_vector_and_keyword_rankings():
    row = lambda i: (i, f"doc-{i}", f"project-{i}", f"text {i}", f"{i}.pdf", None, 1, "capability", "past_proposal")
    s, pool = _store(results=[[row("a"), row("b")], [row("b"), row("c")]])
    hits = s.search(COMPANY, "single sign on azure", [0.1, 0.2], 2)
    assert [h["source"] for h in hits] == ["b.pdf", "a.pdf"] and hits[0]["backend"] == "pgvector"
    assert hits[0]["doc_id"] == "doc-b" and hits[0]["project_id"] == "project-b"
    sqls = [q for q, _ in pool.log]
    assert any("hnsw.ef_search" in q for q in sqls)                      # ANN candidate list widened for the company index
    assert any("<=>" in q for q in sqls) and any("to_tsquery" in q for q in sqls)


def test_keyword_only_search_when_there_is_no_query_vector():
    s, pool = _store(results=[[("a", "doc-a", "project-a", "t", "a.pdf", None, 1, "rate", "rate_card")]])
    assert [h["source"] for h in s.search(COMPANY, "rate card hourly", None, 5)] == ["a.pdf"]
    assert not any("<=>" in q for q, _ in pool.log)


def test_multi_project_company_search_keeps_reference_project_metadata_and_filter():
    row = ("chunk-1", "doc-1", "ref-1", "past proposal text", "proposal.docx", "Overview", 2, "capability", "past_proposal")
    s, pool = _store(results=[[row]])
    hits = s.search(COMPANY, "proposal methodology", None, 5, project_ids=["ref-1", "ref-2"])
    assert hits[0]["project_id"] == "ref-1"
    assert hits[0]["doc_id"] == "doc-1"
    assert hits[0]["category"] == "past_proposal"
    query = next((q, params) for q, params in pool.log if "FROM company_knowledge_index" in q)
    assert "project_id = ANY(%s)" in query[0]
    assert ["ref-1", "ref-2"] in query[1]


def test_customer_search_is_always_filtered_by_project_and_uses_exact_scan():
    s, pool = _store(results=[[], []])
    s.search(CUSTOMER, "requirement text here", [0.1], 5, project_id="proj-7")
    for q, params in pool.log:
        if "FROM customer_rfp_index" in q:
            assert "project_id = %s" in q and "proj-7" in params
    assert not any("hnsw.ef_search" in q for q, _ in pool.log)           # no ANN tuning: customer table has no HNSW index


def test_project_kb_search_uses_project_filter_and_exact_vector_scan():
    s, pool = _store(results=[[], []])
    s.search(COMPANY, "methodology delivery phases", [0.1], 5, project_id="proj-7")
    assert any(q == "SET LOCAL enable_indexscan = off" for q, _ in pool.log)
    queries = [(q, params) for q, params in pool.log if "FROM company_knowledge_index" in q]
    assert queries and all("project_id = %s" in q and "proj-7" in params for q, params in queries)
    assert not any("hnsw.ef_search" in q for q, _ in pool.log)


def test_multi_project_vector_search_disables_hnsw_post_filtering():
    s, pool = _store(results=[[], []])
    s.search(COMPANY, "methodology delivery phases", [0.1], 5, project_ids=["ref-1", "ref-2"])

    assert any(q == "SET LOCAL enable_indexscan = off" for q, _ in pool.log)
    assert not any("hnsw.ef_search" in q for q, _ in pool.log)


def test_create_builds_hnsw_only_on_the_company_table_and_refuses_a_dimension_change():
    s, pool = _store(results=[[(1536,)], [(1536,)], [(1536,)]])
    with mock.patch.object(config, "EMBED_DIMS", 1536):
        s.create()
    ddl = [q for q, _ in pool.log]
    assert sum("USING hnsw" in q for q in ddl) == 1 and any("company_knowledge_index_vec" in q for q in ddl)
    assert sum("USING gin" in q for q in ddl) == 3 and any("vector(1536)" in q for q in ddl)
    s2, _ = _store(results=[[(768,)]])
    with mock.patch.object(config, "EMBED_DIMS", 1536), pytest.raises(RuntimeError, match="reindex --rebuild"):
        s2.create()


def test_health_reports_missing_extension():
    s, _ = _store(results=[[]])
    assert s.health()["ok"] is False
    s, _ = _store(results=[[("0.8.0",)]])
    h = s.health(); assert h["ok"] and h["pgvector_version"] == "0.8.0"


def test_config_rejects_azure_search_backend(monkeypatch=None):
    import importlib
    with mock.patch.dict(os.environ, {"VECTOR_BACKEND": "azure"}), pytest.raises(ValueError, match="no longer supported"):
        importlib.reload(config)
    importlib.reload(config)                                             # restore


@pytest.mark.skipif(not os.getenv("PG_TEST_DSN"), reason="set PG_TEST_DSN to a throwaway Postgres+pgvector database to run")
def test_integration_roundtrip_against_real_postgres():
    with mock.patch.object(config, "PG_DSN", os.environ["PG_TEST_DSN"]), mock.patch.object(config, "EMBED_DIMS", 4), \
            mock.patch.object(config, "EMBEDDINGS_ENABLED", True):
        s = PgVectorStore(); s.drop_all(); s.create()
        s.add(COMPANY, [{"id": "1", "doc_id": "d1", "text": "We deliver single sign on with Azure AD for hospital portals.", "source": "A.pdf", "page": 3, "doc_type": "capability", "embedding": [1, 0, 0, 0]},
                        {"id": "2", "doc_id": "d2", "text": "Our rate card lists a developer at 65 per hour.", "source": "B.pdf", "doc_type": "rate", "embedding": [0, 1, 0, 0]},
                        {"id": "3", "doc_id": "d3", "project_id": "ref-one", "text": "shared architecture reference", "source": "C.pdf", "embedding": [0.5, 0.5, 0, 0]},
                        {"id": "4", "doc_id": "d4", "project_id": "ref-two", "text": "shared architecture reference", "source": "D.pdf", "embedding": [0.5, 0.5, 0, 0]}])
        assert s.search(COMPANY, "single sign on", [1, 0, 0, 0], 2)[0]["source"] == "A.pdf"          # vector + keyword agree
        assert s.search(COMPANY, "completely different words zebra", [0, 1, 0, 0], 1)[0]["source"] == "B.pdf"   # vector-only hit
        assert s.search(COMPANY, "developer rate hour", None, 2)[0]["source"] == "B.pdf"             # keyword-only
        s.add(CUSTOMER, [{"id": "3", "project_id": "p1", "text": "must support single sign on", "source": "rfp.pdf", "embedding": [1, 0, 0, 0]}])
        assert s.search(CUSTOMER, "single sign on", [1, 0, 0, 0], 5, project_id="p2") == []          # project isolation
        scoped = s.search(COMPANY, "shared architecture", [0.5, 0.5, 0, 0], 5, project_ids=["ref-one"])
        assert [hit["project_id"] for hit in scoped] == ["ref-one"]
        s.delete(COMPANY, doc_id="d1"); assert all(h["source"] != "A.pdf" for h in s.search(COMPANY, "single sign on", [1, 0, 0, 0], 5))
        assert s.health()["ok"]
        s.drop_all()
