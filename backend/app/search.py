"""
Search layer used by agents, chat and ingestion. It hides WHICH vector store is used (see vectorstore.py).

    index_documents(index, chunks, project_id)  -> embed + store chunks
    search(query, index, project_id, top)       -> hybrid search (pgvector: vector + full-text, RRF), returns chunk and source provenance
    delete_documents(index, doc_id/project_id)  -> remove chunks

Indexes:
    company-knowledge-index  Project-specific knowledge-base documents from the Upload page
    customer-rfp-index       the client requirement uploaded on the Ask page, ALWAYS filtered by project_id
"""
import logging, uuid
from concurrent.futures import ThreadPoolExecutor
from . import config
from .vectorstore import get_store, COMPANY, INDEXES

log = logging.getLogger(__name__)

def create_indexes():
    """Create the pgvector tables and indexes (idempotent; also runs automatically when the API starts)."""
    get_store().create()


def health() -> dict:
    """Vector store status for /health. Never raises."""
    try:
        return get_store().health()
    except Exception as e:
        return {"ok": False, "backend": config.VECTOR_BACKEND, "error": str(e)[:200]}


def index_documents(index: str, docs: list[dict], project_id: str | None = None) -> int:
    """docs: [{text, source, page, section, doc_type, (id), (doc_id), (category)}] -> embeds them and stores them."""
    if not docs:
        return 0
    store = get_store()
    rows = [{**d, "id": d.get("id") or uuid.uuid4().hex, "project_id": project_id or ""} for d in docs]
    if store.uses_embeddings:
        from . import llm
        for i in range(0, len(rows), 64):                           # embed 64 chunks at a time
            for r, v in zip(rows[i:i + 64], llm.embed([r["text"] for r in rows[i:i + 64]])):
                r["embedding"] = v
    store.add(index, rows)
    return len(rows)


def delete_documents(index: str, doc_id: str | None = None, project_id: str | None = None):
    get_store().delete(index, doc_id=doc_id, project_id=project_id)


def search(query: str, index: str = COMPANY, project_id: str | None = None, top: int = 5,
           project_ids: list[str] | None = None) -> list[dict]:
    """Company knowledge can be scoped to one or many reference projects; customer RFPs stay project-isolated."""
    if index != COMPANY and not project_id:
        raise PermissionError("project_id is required for customer-specific indexes")
    if index == COMPANY and not project_id and project_ids is None:
        raise PermissionError("project_id or project_ids is required for project-specific company knowledge")
    if project_ids is not None and not project_ids:
        return []
    store = get_store()
    qvec = None
    if store.uses_embeddings:
        from . import llm
        try:
            qvec = llm.embed([query])[0]
        except Exception as e:                                     # embedding service hiccup: degrade to keyword search, don't fail the request
            log.warning("Query embedding failed (%s); falling back to keyword-only search", e)
    return store.search(index, query, qvec, top, project_id, project_ids)


def search_many(queries: list[str], index: str = COMPANY, project_ids: list[str] | None = None,
                project_id: str | None = None, top: int = 5, max_workers: int = 8) -> list[list[dict]]:
    """Embed a query batch once, then search concurrently with a bounded worker pool."""
    if not queries:
        return []
    if index != COMPANY and not project_id:
        raise PermissionError("project_id is required for customer-specific indexes")
    if index == COMPANY and not project_id and project_ids is None:
        raise PermissionError("project_id or project_ids is required for project-specific company knowledge")
    if project_ids is not None and not project_ids:
        return [[] for _ in queries]

    store = get_store()
    vectors = [None] * len(queries)
    if store.uses_embeddings:
        from . import llm
        try:
            embeddings = llm.embed(queries)
            if len(embeddings) != len(queries):
                raise ValueError("Embedding response count does not match the query count.")
            vectors = embeddings
        except Exception as exc:
            log.warning("Batched query embeddings failed (%s); falling back to keyword-only search", exc)

    def run(item):
        query, vector = item
        return store.search(index, query, vector, top, project_id, project_ids)

    with ThreadPoolExecutor(max_workers=min(max_workers, len(queries))) as executor:
        return list(executor.map(run, zip(queries, vectors)))


def search_by_doc_type(doc_type: str, index: str = COMPANY, project_ids: list[str] | None = None) -> list[dict]:
    """Return every chunk of a type within selected projects, without similarity top-k truncation."""
    if index != COMPANY:
        raise ValueError("Document-type filtering is only available for company knowledge.")
    if not project_ids:
        return []
    return get_store().filter_by_doc_type(index, doc_type, project_ids)


if __name__ == "__main__":
    create_indexes()
    print(f"Indexes ready on backend '{config.VECTOR_BACKEND}': {health()}. Upload your documents on the Knowledge Base page.")
