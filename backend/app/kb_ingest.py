"""
Knowledge-base ingestion (the "Upload" page). NO agents are needed here - it is a plain pipeline:

    uploaded file -> 1. parse text (PDF/DOCX/PPTX/XLSX/TXT, OCR for scans)
                  -> 2. cut into chunks (see parsing.py)
                  -> 3. tag every chunk with a type (rate / methodology / vendor / pattern / case_study / capability ...)
                  -> 4. save chunks in SQL  (source of truth, lets us re-index on another backend later)
                  -> 5. embed + index them in the vector store (PostgreSQL + pgvector)

The `doc_type` tag matters: the Estimation agent only trusts chunks tagged "rate", the WBS agent looks for
"methodology", the Solution agent for "pattern" / "capability" / "case_study".
"""
import hashlib, logging, re, threading
from datetime import datetime
from pathlib import Path
from . import db, search
from .parsing import parse_file
from .vectorstore import COMPANY

log = logging.getLogger(__name__)

ALLOWED_EXT = (".pdf", ".docx", ".pptx", ".xlsx", ".txt")
DOC_TYPE_OVERRIDES = ("client_requirement", "capability", "methodology", "pattern", "case_study", "rate", "vendor", "other")
RFP_FILENAME = re.compile(r"(?:^|[_.\s-])(?:rfp|request[_.\s-]+for[_.\s-]+proposal|customer[_.\s-]+rfp|tender)(?=$|[_.\s-])", re.I)

# What the person picks on the Upload page -> default tag for chunks of that file
CATEGORIES = {
    "past_proposal": "Past proposal we submitted",
    "client_document": "Past client document / RFP",
    "vendor_document": "Vendor documents",
    "methodology": "Methodologies",
    "case_study": "Case study",
    "rate_card": "Rate card / pricing",
    "other": "Other company document",
}

CATEGORIES_FOLDER = {
    "past_proposal": "past_proposals",
    "client_document": "client_documents",
    "vendor_document": "vendor_documents",
    "methodology": "methodologies",
    "case_study": "client_documents",
    "rate_card": "vendor_documents",
    "other": "other",
}

# Keyword rules, first match wins. They refine the default tag chunk by chunk
# (a past proposal contains rate tables, methodology slides, architecture pages ... all in one file).
TAG_RULES = [
    ("rate", r"rate card|hourly rate|per hour|/\s?hr\b|\bday rate"),
    ("vendor", r"licen[cs]e cost|subscription|per month|monthly cost|consumption|infrastructure cost|hosting cost"),
    ("methodology", r"methodolog|\bsprint|agile|waterfall|hypercare|discovery phase|delivery approach"),
    ("pattern", r"reference architecture|solution architecture|api gateway|micro-?services|component diagram|deployment architecture"),
    ("case_study", r"case study|client:|customer:|results achieved|outcome|successfully delivered"),
]
# If no rule matches, use the category default. NOTE: "client_requirement" is NEVER treated as company capability
# (a past client's "the vendor must do X" is not proof that WE can do X) - see mapping_agent.py.
DEFAULT_TAG = {"past_proposal": "capability", "client_document": "client_requirement", "case_study": "case_study",
               "vendor_document": "vendor", "methodology": "methodology", "rate_card": "rate", "other": "capability"}

_ingestion_lock = threading.Lock()
_ingesting: set[str] = set()


def ingestion_in_progress(doc_id: str) -> bool:
    with _ingestion_lock:
        return doc_id in _ingesting


def is_customer_rfp(filename: str, text: str) -> bool:
    if RFP_FILENAME.search(Path(filename or "").name):
        return True
    content = text or ""
    response_instructions = bool(re.search(r"\bresponse\s+instructions?\b", content, re.I))
    vendor_obligation = bool(re.search(r"\bthe\s+vendor\s+shall\b|\bvendor\s+must\b", content, re.I))
    numbered_sections = len(re.findall(
        r"(?m)^\s*\d+(?:\.\d+)*[.)]?\s+(?:scope\s+of\s+work|non[- ]functional\s+requirements|requirements)\b",
        content,
        re.I,
    ))
    return response_instructions or (vendor_obligation and numbered_sections > 0) or numbered_sections >= 2


def tag_chunk(
    text: str,
    category: str,
    filename: str = "",
    doc_type_override: str | None = None,
    customer_rfp: bool = False,
) -> str:
    if doc_type_override:
        if doc_type_override not in DOC_TYPE_OVERRIDES:
            raise ValueError(f"Unknown document-type override: {doc_type_override}")
        return doc_type_override
    if category == "client_document" or customer_rfp or is_customer_rfp(filename, text):
        return "client_requirement"                      # customer RFPs never become capability evidence
    for tag, rx in TAG_RULES:
        if re.search(rx, text, re.I):
            return tag
    return DEFAULT_TAG.get(category, "capability")


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def update_session_status(s, session_id: str | None):
    if not session_id:
        return
    upload = s.get(db.UploadSession, session_id)
    if not upload:
        return
    statuses = [
        status for (status,) in s.query(db.KbDocument.status)
        .join(db.Project, db.Project.id == db.KbDocument.project_id)
        .filter(db.Project.upload_session_id == session_id, db.Project.project_type == "reference")
        .all()
    ]
    if not statuses:
        upload.knowledge_base_status = "empty"
    elif any(status in ("uploaded", "extracting", "indexing") for status in statuses):
        upload.knowledge_base_status = "building"
    elif any(status == "failed" for status in statuses):
        upload.knowledge_base_status = "failed"
    else:
        upload.knowledge_base_status = "ready"
    upload.updated_at = datetime.utcnow()


def ingest_document(doc_id: str):
    """Run steps 1-5 for one document. Meant to run in a background thread; progress is written to kb_documents.status."""
    s = db.SessionLocal()
    try:
        d = s.get(db.KbDocument, doc_id)
        try:
            d.status = "extracting"; s.commit()
            chunks = parse_file(Path(d.storage_path))                              # 1 + 2
            if not chunks:
                raise ValueError("No readable text found (empty or unreadable file)")
            whole_text = "\n".join(c.get("text", "") for c in chunks)
            customer_rfp = is_customer_rfp(d.filename, whole_text)
            detected_types = {
                tag_chunk(c["text"], d.category, d.filename, customer_rfp=customer_rfp)
                for c in chunks
            }
            rows = [db.KbChunk(doc_id=d.id, project_id=d.project_id, text=c["text"], source=d.filename, page=c.get("page"), section=c.get("section"),
                               doc_type=tag_chunk(c["text"], d.category, d.filename, d.doc_type_override, customer_rfp),
                               category=d.category) for c in chunks]   # 3
            d.detected_doc_type = (
                "client_requirement" if customer_rfp else next(iter(detected_types)) if len(detected_types) == 1 else "mixed"
            )
            s.add_all(rows); s.flush()                                             # 4 (flush gives every chunk its id)
            d.status = "indexing"; d.chunk_count = len(rows); s.commit()
            search.index_documents(COMPANY, [chunk_to_index_row(r) for r in rows], d.project_id)  # 5
            d.status = "ready"
            s.commit()
        except Exception as e:
            s.rollback()
            d = s.get(db.KbDocument, doc_id)
            d.status, d.error = "failed", str(e)[:500]
            s.query(db.KbChunk).filter_by(doc_id=doc_id).delete()                  # never leave half-indexed data behind
            search.delete_documents(COMPANY, doc_id=doc_id)
            d.chunk_count = 0
        if d.status == "ready" and d.replaces_doc_id:
            old_id = d.replaces_doc_id
            try:
                old = s.get(db.KbDocument, old_id)
                if old:
                    search.delete_documents(COMPANY, doc_id=old_id)
                    s.query(db.KbChunk).filter_by(doc_id=old_id).delete()
                    Path(old.storage_path).unlink(missing_ok=True)
                    s.delete(old)
                d.replaces_doc_id = None
                s.commit()
            except Exception:
                s.rollback()
                log.exception("New KB document %s indexed, but old version %s could not be retired", doc_id, old_id)
        project = s.get(db.Project, d.project_id)
        update_session_status(s, project.upload_session_id if project else None)
        s.commit()
    finally:
        s.close()


def chunk_to_index_row(r) -> dict:
    """KbChunk (SQL row) -> dict that search.index_documents understands. Used by ingestion AND by reindex."""
    return {"id": r.id, "chunk_id": r.id, "doc_id": r.doc_id, "project_id": r.project_id, "text": r.text, "source": r.source, "page": r.page, "section": r.section,
            "doc_type": r.doc_type, "category": r.category}


def delete_document(s, doc_id: str):
    """Remove a document everywhere: vector index, SQL chunks, stored file."""
    d = s.get(db.KbDocument, doc_id)
    if not d:
        return False
    project = s.get(db.Project, d.project_id)
    session_id = project.upload_session_id if project else None
    search.delete_documents(COMPANY, doc_id=doc_id)
    s.query(db.KbChunk).filter_by(doc_id=doc_id).delete()
    Path(d.storage_path).unlink(missing_ok=True)
    s.delete(d)
    update_session_status(s, session_id)
    s.commit()
    return True


def start_ingestion(doc_ids: list[str]):
    """Process the uploaded documents one after another in ONE background thread (gentle on embedding-API rate limits)."""
    with _ingestion_lock:
        queued = [doc_id for doc_id in doc_ids if doc_id not in _ingesting]
        _ingesting.update(queued)
    if not queued:
        return

    def run():
        for doc_id in queued:
            try:
                ingest_document(doc_id)
            except Exception as exc:
                log.exception("Knowledge-base ingestion failed for document %s", doc_id)
                with db.SessionLocal() as s:
                    document = s.get(db.KbDocument, doc_id)
                    if document:
                        document.status, document.error = "failed", str(exc)[:500]
                        project = s.get(db.Project, document.project_id)
                        update_session_status(s, project.upload_session_id if project else None)
                        s.commit()
            finally:
                with _ingestion_lock:
                    _ingesting.discard(doc_id)

    threading.Thread(target=run, daemon=True).start()
