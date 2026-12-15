"""
Rebuild the pgvector index from what is already stored (no files are re-uploaded, no agents are re-run).

Use it when:
  * you move to a new / empty Postgres (restored the SQL tables but not the vector tables)
  * you change the embedding model or EMBEDDING_DIMENSIONS      -> add --rebuild
  * you add an embedding deployment after uploading documents in keyword-only mode
  * you start the app in local demo mode (the in-memory store is filled from SQL at startup)

Run inside backend/:
    python -m app.reindex              # re-embed every knowledge-base chunk stored in SQL
    python -m app.reindex --rebuild    # drop + recreate the vector tables first (needed when the vector size changed)

What is rebuilt
  1. company-knowledge-index : from the kb_chunks SQL table (text is the source of truth).
  2. customer-rfp-index      : only with --rebuild or --customers. The uploaded RFP files are parsed again and re-indexed per project.
"""
import logging, sys
from pathlib import Path
from . import config, db, search
from .kb_ingest import chunk_to_index_row
from .vectorstore import COMPANY, CUSTOMER

log = logging.getLogger(__name__)


def reindex_customers(s) -> int:
    """Re-parse the stored client RFP files of every project and index them again (project_id isolation is kept)."""
    from .parsing import parse_file
    total = 0
    for pid in [p for (p,) in s.query(db.Document.project_id).distinct()]:
        chunks = []
        for d in s.query(db.Document).filter_by(project_id=pid):
            if d.storage_path and Path(d.storage_path).exists():
                try:
                    chunks += parse_file(Path(d.storage_path))
                except Exception as e:
                    log.warning("Skipping %s: %s", d.filename, e)
        search.delete_documents(CUSTOMER, project_id=pid)
        total += search.index_documents(CUSTOMER, [{**c, "doc_type": "rfp"} for c in chunks], pid)
    return total


def reindex_kb_project(project_id: str) -> int:
    """Rebuild the migrated project's company-knowledge chunks with its isolation metadata."""
    s = db.SessionLocal()
    try:
        total = 0
        docs = s.query(db.KbDocument).filter_by(project_id=project_id, status="ready").all()
        for doc in docs:
            rows = s.query(db.KbChunk).filter_by(doc_id=doc.id, project_id=project_id).all()
            search.delete_documents(COMPANY, doc_id=doc.id)
            total += search.index_documents(COMPANY, [chunk_to_index_row(row) for row in rows], project_id)
        return total
    finally:
        s.close()


def retag_document(document, chunks) -> bool:
    """Recompute document/chunk classifications from stored text before indexing."""
    from .kb_ingest import tag_chunk, is_customer_rfp
    content = "\n".join(chunk.text or "" for chunk in chunks)
    customer_rfp = is_customer_rfp(document.filename, content)
    detected_types = {
        tag_chunk(chunk.text or "", document.category, document.filename, customer_rfp=customer_rfp)
        for chunk in chunks
    }
    for chunk in chunks:
        chunk.doc_type = tag_chunk(
            chunk.text or "", document.category, document.filename,
            document.doc_type_override, customer_rfp,
        )
    document.detected_doc_type = (
        "client_requirement" if customer_rfp else next(iter(detected_types)) if len(detected_types) == 1 else "mixed"
    )
    return bool(chunks)


def retag_existing(s) -> int:
    updated = 0
    for document in s.query(db.KbDocument).all():
        chunks = s.query(db.KbChunk).filter_by(doc_id=document.id).all()
        if retag_document(document, chunks):
            updated += len(chunks)
    s.commit()
    return updated


def run(recreate: bool = True, rebuild: bool = False, customers: bool = False, retag: bool = False) -> int:
    store = search.get_store()
    if rebuild:
        store.drop_all()
    if recreate or rebuild:
        search.create_indexes()
    s = db.SessionLocal()
    try:
        if retag:
            count = retag_existing(s)
            log.info("Re-tagged %d knowledge-base chunks.", count)
        ids = [i for (i,) in s.query(db.KbDocument.id).filter_by(status="ready")]
        total = 0
        for doc_id in ids:                                      # one document at a time keeps memory small
            rows = s.query(db.KbChunk).filter_by(doc_id=doc_id).all()
            search.delete_documents(COMPANY, doc_id=doc_id)     # avoid duplicates if reindex is re-run
            project_id = s.query(db.KbDocument.project_id).filter(db.KbDocument.id == doc_id).scalar()
            total += search.index_documents(COMPANY, [chunk_to_index_row(r) for r in rows], project_id)
        if rebuild or customers:
            n = reindex_customers(s)
            print(f"Re-indexed {n} client RFP chunks.")
        return total
    finally:
        s.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    db.init_db()
    flags = set(sys.argv[1:])
    print(f"Backend: {config.VECTOR_BACKEND}  (embeddings: {'on' if config.EMBEDDINGS_ENABLED else 'off - keyword search only'})")
    print(f"Re-indexed {run(rebuild='--rebuild' in flags, customers='--customers' in flags, retag='--retag' in flags)} knowledge-base chunks.")
