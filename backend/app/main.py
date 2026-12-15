import asyncio, io, json, logging, os, shutil, time, re, tempfile
from datetime import datetime
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, Form, Header, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field
from typing import Literal
from . import config, db, events, kb_ingest, llm, responses, search, service, transcription
from .auth import authorization_matches, validate_api_token_config
from .agents.registry import AGENTS
from .document_tools import read_project_zip, render_document_preview
from .deliverables import DELIVERABLES, resolve_plan
from .costing import estimation_fingerprint
from .orchestration import checkpoints
from .validation_results import failed_validation_checks
from .rfp_names import suggest_names
from .requirements import stable_requirement_key
from .vectorstore import COMPANY, INDEXES

app = FastAPI(title="ProposalAI")
app.add_middleware(CORSMiddleware, allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:5173").split(","), allow_methods=["*"], allow_headers=["*"])
log = logging.getLogger("proposalai")
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
pending_kb_reindex = db.init_db()
def migrate_legacy_kb():
    """Keep unassigned pre-project KB uploads accessible without exposing them to every project."""
    s = db.SessionLocal()
    try:
        docs = s.query(db.KbDocument).filter(db.KbDocument.project_id.is_(None)).all()
        if not docs:
            return None
        upload_session = db.current_upload_session(s)
        p = db.Project(name="Imported Knowledge Base", upload_session_id=upload_session.id, project_type="reference")
        s.add(p); s.flush()
        for d in docs:
            d.project_id = p.id
            for chunk in s.query(db.KbChunk).filter_by(doc_id=d.id):
                chunk.project_id = p.id
            source = Path(d.storage_path)
            if source.is_file():
                folder = kb_ingest.CATEGORIES_FOLDER.get(d.category, "other")
                target_dir = (config.STORAGE_DIR / "knowledge_base" / f"Imported_Knowledge_Base_{p.id[:8]}" / folder).resolve()
                target_dir.mkdir(parents=True, exist_ok=True)
                target = target_dir / (re.sub(r"[^A-Za-z0-9._-]+", "_", Path(d.filename).name).strip("._") or f"{d.id}{source.suffix}")
                stem, suffix, counter = target.stem, target.suffix, 1
                while target.exists() and target.resolve() != source.resolve():
                    target = target_dir / f"{stem}_{counter}{suffix}"
                    counter += 1
                if target.resolve() != source.resolve():
                    shutil.move(str(source), str(target))
                d.storage_path = str(target)
        s.commit()
        db.audit(s, p.id, "legacy_kb_migrated", f"{len(docs)} legacy document(s) assigned to imported project")
        log.info("Assigned %d legacy knowledge-base documents to project %s", len(docs), p.id)
        return p.id
    finally:
        s.close()


legacy_kb_project_id = migrate_legacy_kb()
if config.VECTOR_BACKEND == "local":        # the in-memory demo store is empty after a restart: refill it from the SQL chunks
    from . import reindex
    reindex.run(recreate=False)
else:                                       # pgvector: make sure the tables / indexes exist (idempotent). Keep the API up if Postgres is down; /health shows why.
    try:
        search.create_indexes()
        for project_id in sorted(set(pending_kb_reindex + ([legacy_kb_project_id] if legacy_kb_project_id else []))):
            from . import reindex
            reindex.reindex_kb_project(project_id)
            db.clear_kb_index_pending(project_id)
    except Exception as e:
        log.error("Could not prepare the pgvector tables: %s", e)


def auth(authorization: Optional[str] = Header(None)):
    if not authorization_matches(authorization, config.API_TOKEN):
        raise HTTPException(401, "Invalid or missing token")


def copy_upload_limited(source, destination: Path):
    total = 0
    try:
        with destination.open("wb") as target:
            while True:
                chunk = source.read(1024 * 1024)
                if not chunk:
                    return
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "Each uploaded document must be 25 MB or smaller.")
                target.write(chunk)
    except HTTPException:
        destination.unlink(missing_ok=True)
        raise


def read_upload_limited(source) -> bytes:
    data, total = [], 0
    while True:
        chunk = source.read(1024 * 1024)
        if not chunk:
            return b"".join(data)
        total += len(chunk)
        if total > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "Each uploaded document must be 25 MB or smaller.")
        data.append(chunk)


def session():
    s = db.SessionLocal()
    try: yield s
    finally: s.close()


def recover_stuck_jobs():
    kb_ids, rfp_ids, upload_ids = [], set(), set()
    with db.SessionLocal() as s:
        stuck_kb = s.query(db.KbDocument).filter(db.KbDocument.status.in_(("uploaded", "extracting", "indexing"))).all()
        for document in stuck_kb:
            kb_ids.append(document.id)
            document.status, document.error, document.chunk_count = "uploaded", None, 0
            s.query(db.KbChunk).filter_by(doc_id=document.id).delete()
            project = s.get(db.Project, document.project_id) if document.project_id else None
            if project and project.upload_session_id:
                upload_ids.add(project.upload_session_id)

        stuck_documents = s.query(db.Document).filter(db.Document.status.in_(("extracting", "analyzing"))).all()
        for document in stuck_documents:
            document.status, document.error = "uploaded", None
            rfp_ids.add(document.project_id)
        for project in s.query(db.Project).filter_by(status="processing", project_type="rfp").all():
            rfp_ids.add(project.id)
            project.status = "created"

        upload_ids.update(row.id for row in s.query(db.UploadSession.id).all())
        for session_id in upload_ids:
            kb_ingest.update_session_status(s, session_id)
        s.commit()

    retry_ids = []
    for doc_id in kb_ids:
        try:
            search.delete_documents(COMPANY, doc_id=doc_id)
            retry_ids.append(doc_id)
        except Exception as exc:
            log.exception("Could not clear a stuck KB index for document %s", doc_id)
            with db.SessionLocal() as s:
                document = s.get(db.KbDocument, doc_id)
                if document:
                    document.status, document.error = "failed", f"Could not recover previous index: {exc}"[:500]
                    project = s.get(db.Project, document.project_id) if document.project_id else None
                    kb_ingest.update_session_status(s, project.upload_session_id if project else None)
                    s.commit()
    if retry_ids:
        kb_ingest.start_ingestion(retry_ids)
    for project_id in sorted(rfp_ids):
        service.start_processing(project_id)
    return {"kb_documents": len(retry_ids), "rfp_projects": len(rfp_ids)}


@app.on_event("startup")
def recover_interrupted_work():
    validate_api_token_config(os.getenv("APP_API_TOKEN"), os.getenv("ENV"))
    recover_stuck_jobs()


def project_or_404(s, pid):
    p = s.get(db.Project, pid)
    if not p: raise HTTPException(404, "Project not found")
    if service.project_is_deleting(pid):
        raise HTTPException(409, "Project deletion is in progress")
    return p


def rfp_project_or_404(s, pid):
    p = project_or_404(s, pid)
    if p.project_type != "rfp":
        raise HTTPException(400, "This operation is only available for RFP sub-sessions")
    return p


def remove_file_under(path: Optional[str], roots: list[Path]):
    if not path:
        return
    target = Path(path).resolve()
    for root in roots:
        base = root.resolve()
        if target != base and base not in target.parents:
            continue
        if target.exists() and target.is_file():
            target.unlink()
        return
    raise HTTPException(500, "Refusing to delete a project file outside its storage directory")


def remove_project_directory(root: Path, name: str):
    base = root.resolve()
    target = (root / name).resolve()
    if base not in target.parents:
        raise HTTPException(500, "Refusing to delete a directory outside project storage")
    if target.exists():
        if not target.is_dir():
            raise HTTPException(500, "Project storage path is not a directory")
        shutil.rmtree(target)


def reference_project_directory(project, project_id: str) -> Path:
    safe_name = re.sub(r"[^A-Za-z0-9]+", "_", project.name.strip()).strip("_")[:80] or "project"
    root = config.STORAGE_DIR / "knowledge_base"
    if project.upload_session_id:
        root = root / f"kb_session_{project.upload_session_id}" / "reference_projects"
    return (root / f"{safe_name}_{project_id[:8]}").resolve()


def rfp_sub_session_directory(project, project_id: str) -> Path:
    safe_name = re.sub(r"[^A-Za-z0-9]+", "_", project.name.strip()).strip("_")[:80] or "proposal"
    root = config.STORAGE_DIR / "knowledge_base"
    if project.upload_session_id:
        root = root / f"kb_session_{project.upload_session_id}"
    return (root / "rfp_sub_sessions" / f"{safe_name}_{project_id[:8]}").resolve()


def rfp_document_directory(project, project_id: str) -> Path:
    return rfp_sub_session_directory(project, project_id) / "rfp_documents"


class ProjectIn(BaseModel):
    name: str
    upload_session_id: Optional[str] = None
    project_type: Literal["reference", "rfp"] = "rfp"
class KnowledgeBaseSessionIn(BaseModel): name: str
class ChatIn(BaseModel): message: str; history: list[dict] = []; instructions: str = ""; selected_deliverables: list[str] = []; session_id: Optional[str] = None; selected_document_id: Optional[str] = None
class RephraseIn(BaseModel): instructions: str
class GenerateIn(BaseModel): selected_deliverables: list[str]; generation_instructions: str = ""; assumptions: list[str] = []; selected_document_id: Optional[str] = None
class RateOverrideIn(BaseModel):
    rate: float = Field(ge=0)
    currency: str


class ApprovalIn(BaseModel):
    approved: bool
    note: str = ""
    rate_overrides: dict[str, RateOverrideIn] = Field(default_factory=dict)


class RequirementIn(BaseModel):
    description: str = Field(min_length=1)
    category: str = "Functional"
    priority: str = "Mandatory"
    source_document: str = "User-added"
    page: Optional[int] = None
    section: Optional[str] = None
class ReviewIn(BaseModel): edited: Optional[str] = None; status: Optional[str] = None; note: Optional[str] = None


@app.get("/api/v1/health")
def health():
    v = search.health()
    modes = llm.mode_label()
    modes["transcription"] = "azure-whisper" if config.WHISPER_ENABLED else "unconfigured"
    return {"ok": bool(v.get("ok")), "modes": modes, "vector": v, "demo_mode": config.LLM_DEMO_MODE or config.SEARCH_DEMO_MODE}


@app.post("/api/v1/transcriptions", dependencies=[Depends(auth)])
async def create_transcription(file: UploadFile = File(...)):
    return await transcription.transcribe_audio(file)


@app.get("/api/v1/deliverable-types", dependencies=[Depends(auth)])
def types(): return [{"id": k, "label": v["label"], "description": v["desc"]} for k, v in DELIVERABLES.items()]


# =====================================================================================================
# KNOWLEDGE BASE  (Upload page): project-scoped documents -> chunks -> vector index
# =====================================================================================================
@app.get("/api/v1/kb/categories", dependencies=[Depends(auth)])
def kb_categories(): return [{"id": k, "label": v} for k, v in kb_ingest.CATEGORIES.items()]


@app.post("/api/v1/kb/upload", dependencies=[Depends(auth)])
def kb_upload(project_id: str = Form(...), files: list[UploadFile] = File(...), category: str = Form("past_proposal"),
              doc_type_override: Optional[str] = Form(None), s=Depends(session)):
    """Accepts many files at once. Each file is saved, then parsed + indexed in the background (poll /kb/documents)."""
    p = project_or_404(s, project_id)
    if p.project_type != "reference":
        raise HTTPException(400, "Knowledge-base documents can only be uploaded to a reference project")
    if not project_id.strip():
        raise HTTPException(400, "Project name is required")
    if category not in kb_ingest.CATEGORIES:
        raise HTTPException(400, f"Unknown category: {category}")
    doc_type_override = (doc_type_override or "").strip() or None
    if doc_type_override and doc_type_override not in kb_ingest.DOC_TYPE_OVERRIDES:
        raise HTTPException(400, f"Unknown document-type override: {doc_type_override}")
    category_dir = kb_ingest.CATEGORIES_FOLDER.get(category, "other")
    project_dir = reference_project_directory(p, project_id)
    kb_root = (config.STORAGE_DIR / "knowledge_base").resolve()
    if kb_root not in project_dir.parents:
        raise HTTPException(400, "Invalid project storage path")
    out, new_ids = [], []
    for f in files:
        filename = f.filename or ""
        ext = Path(filename).suffix.lower()
        if ext not in kb_ingest.ALLOWED_EXT:
            out.append({"filename": filename, "result": "rejected", "detail": f"Unsupported type {ext}"}); continue
        d = db.KbDocument(project_id=project_id, filename=Path(filename).name, storage_path="", category=category,
                          doc_type_override=doc_type_override)
        s.add(d); s.flush()
        target_dir = (project_dir / category_dir).resolve()
        if project_dir not in target_dir.parents:
            raise HTTPException(400, "Invalid category storage path")
        target_dir.mkdir(parents=True, exist_ok=True)
        original_name = Path(filename).name
        safe_filename = re.sub(r"[^A-Za-z0-9._-]+", "_", original_name).strip("._") or f"document{ext}"
        path = target_dir / safe_filename
        counter = 1
        stem, suffix = path.stem, path.suffix
        while path.exists():
            path = target_dir / f"{stem}_{counter}{suffix}"
            counter += 1
        copy_upload_limited(f.file, path)
        h = kb_ingest.file_hash(path)
        if s.query(db.KbDocument).filter(db.KbDocument.project_id == project_id,
                                          db.KbDocument.content_hash == h,
                                          db.KbDocument.status != "failed").first():
            path.unlink(missing_ok=True); s.delete(d); s.commit()           # same file already in the knowledge base
            out.append({"filename": f.filename, "result": "duplicate", "detail": "Already in the knowledge base"}); continue
        d.storage_path, d.content_hash = str(path), h
        s.commit(); new_ids.append(d.id); out.append({"id": d.id, "filename": d.filename, "result": "queued"})
    if new_ids:
        p.updated_at = datetime.utcnow()
        upload_session = s.get(db.UploadSession, p.upload_session_id)
        if upload_session:
            kb_ingest.update_session_status(s, upload_session.id)
        s.commit()
        db.audit(s, project_id, "kb_upload", f"{len(new_ids)} file(s), category={category}")
        kb_ingest.start_ingestion(new_ids)
    return out


@app.get("/api/v1/kb/documents", dependencies=[Depends(auth)])
def kb_documents(project_id: str = Query(...), s=Depends(session)):
    project = project_or_404(s, project_id)
    if project.project_type != "reference":
        raise HTTPException(400, "Knowledge-base documents are only available on reference projects")
    return [{"id": d.id, "filename": d.filename, "category": d.category, "status": d.status, "error": d.error,
             "doc_type_override": d.doc_type_override, "detected_doc_type": d.detected_doc_type,
             "chunks": d.chunk_count, "uploaded_at": d.created_at, "version": d.version,
             "file_path": d.storage_path} for d in s.query(db.KbDocument).filter_by(project_id=project_id).order_by(db.KbDocument.created_at.desc())]


@app.delete("/api/v1/kb/documents/{doc_id}", dependencies=[Depends(auth)])
def kb_delete(doc_id: str, project_id: str = Query(...), s=Depends(session)):
    project = project_or_404(s, project_id)
    if project.project_type != "reference":
        raise HTTPException(400, "Knowledge-base documents can only be removed from reference projects")
    d = s.query(db.KbDocument).filter_by(id=doc_id, project_id=project_id).first()
    if not d:
        raise HTTPException(404, "Document not found")
    s.query(db.ChatSession).filter_by(project_id=project_id, selected_document_id=doc_id).update(
        {"selected_document_id": None}, synchronize_session=False)
    if not kb_ingest.delete_document(s, doc_id): raise HTTPException(404, "Document not found")
    return {"ok": True}


@app.put("/api/v1/kb/documents/{doc_id}/replace", dependencies=[Depends(auth)])
def kb_replace(doc_id: str, project_id: str = Form(...), file: UploadFile = File(...), s=Depends(session)):
    p = project_or_404(s, project_id)
    if p.project_type != "reference":
        raise HTTPException(400, "Knowledge-base documents can only be replaced on reference projects")
    d = s.query(db.KbDocument).filter_by(id=doc_id, project_id=project_id).first()
    if not d: raise HTTPException(404, "Document not found")
    if Path(file.filename or "").suffix.lower() not in kb_ingest.ALLOWED_EXT:
        raise HTTPException(400, "Unsupported document type")
    project_dir = reference_project_directory(p, project_id)
    target_dir = (project_dir / kb_ingest.CATEGORIES_FOLDER.get(d.category, "other")).resolve()
    if project_dir not in target_dir.parents:
        raise HTTPException(400, "Invalid project storage path")
    target_dir.mkdir(parents=True, exist_ok=True)
    ext = Path(file.filename or "").suffix.lower()
    replacement = db.KbDocument(
        project_id=project_id, filename=Path(file.filename or "").name, storage_path="",
        category=d.category, doc_type_override=d.doc_type_override, version=(d.version or 1) + 1,
        replaces_doc_id=d.id, status="uploaded",
    )
    s.add(replacement)
    s.flush()
    path = target_dir / f"{replacement.id}{ext}"
    copy_upload_limited(file.file, path)
    content_hash = kb_ingest.file_hash(path)
    duplicate = s.query(db.KbDocument).filter(
        db.KbDocument.project_id == project_id, db.KbDocument.id != replacement.id,
        db.KbDocument.content_hash == content_hash, db.KbDocument.status != "failed").first()
    if duplicate:
        path.unlink(missing_ok=True)
        s.rollback()
        raise HTTPException(409, f"That file is already uploaded as {duplicate.filename}")
    replacement.storage_path, replacement.content_hash = str(path), content_hash
    kb_ingest.update_session_status(s, p.upload_session_id)
    s.commit()
    db.audit(s, project_id, "kb_document_replacement_started", replacement.filename)
    kb_ingest.start_ingestion([replacement.id])
    return {"id": replacement.id, "filename": replacement.filename, "status": replacement.status}


@app.get("/api/v1/projects/{pid}/kb-documents/{doc_id}/download", dependencies=[Depends(auth)])
def kb_download(pid: str, doc_id: str, s=Depends(session)):
    project = project_or_404(s, pid)
    if project.project_type != "reference": raise HTTPException(400, "Knowledge-base documents belong to reference projects")
    d = s.query(db.KbDocument).filter_by(id=doc_id, project_id=pid).first()
    if not d or not Path(d.storage_path).is_file(): raise HTTPException(404, "File not found")
    return FileResponse(d.storage_path, filename=d.filename)


@app.get("/api/v1/projects/{pid}/kb-documents/{doc_id}/details", dependencies=[Depends(auth)])
def kb_document_details(pid: str, doc_id: str, s=Depends(session)):
    project = project_or_404(s, pid)
    if project.project_type != "reference": raise HTTPException(400, "Knowledge-base documents belong to reference projects")
    d = s.query(db.KbDocument).filter_by(id=doc_id, project_id=pid).first()
    if not d: raise HTTPException(404, "Document not found")
    try:
        context = service.get_selected_document_context(pid, doc_id)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return {"id": d.id, "filename": d.filename, "status": d.status, "category": d.category, "extracted_text": context["content"]}


@app.get("/api/v1/projects/{pid}/kb-documents/{doc_id}/preview", dependencies=[Depends(auth)])
def kb_preview(pid: str, doc_id: str, s=Depends(session)):
    project = project_or_404(s, pid)
    if project.project_type != "reference": raise HTTPException(400, "Knowledge-base documents belong to reference projects")
    d = s.query(db.KbDocument).filter_by(id=doc_id, project_id=pid).first()
    if not d or not Path(d.storage_path).is_file(): raise HTTPException(404, "File not found")
    try:
        content = render_document_preview(Path(d.storage_path), d.filename)
    except ValueError:
        return FileResponse(d.storage_path, filename=d.filename, content_disposition_type="inline")
    return HTMLResponse(content, headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline';",
                                          "X-Content-Type-Options": "nosniff"})


@app.get("/api/v1/kb/stats", dependencies=[Depends(auth)])
def kb_stats(project_id: str = Query(...), s=Depends(session)):
    """Quick health view of the knowledge base."""
    project = project_or_404(s, project_id)
    if project.project_type != "reference":
        raise HTTPException(400, "Knowledge-base statistics are only available for reference projects")
    from sqlalchemy import func
    by_type = dict(s.query(db.KbChunk.doc_type, func.count()).filter(db.KbChunk.project_id == project_id).group_by(db.KbChunk.doc_type).all())
    return {"documents": s.query(db.KbDocument).filter_by(project_id=project_id, status="ready").count(), "chunks": sum(by_type.values()), "chunks_by_type": by_type,
            "backend": config.VECTOR_BACKEND}


@app.get("/api/v1/kb/search", dependencies=[Depends(auth)])
def kb_search(q: str, project_id: str = Query(...), top: int = 5, s=Depends(session)):
    """Lets the user test the knowledge base ('does it find our past WBS for a portal project?')."""
    project = project_or_404(s, project_id)
    if project.project_type != "reference":
        raise HTTPException(400, "Knowledge-base search requires a reference project")
    return search.search(q, "company-knowledge-index", project_id, min(top, 20))


@app.post("/api/v1/projects", dependencies=[Depends(auth)])
def create_project(b: ProjectIn, s=Depends(session)):
    name = b.name.strip()
    if not name:
        raise HTTPException(400, "Project name is required")
    upload_session = s.get(db.UploadSession, b.upload_session_id) if b.upload_session_id else db.current_upload_session(s)
    if not upload_session:
        raise HTTPException(404, "Upload session not found")
    upload_session.updated_at = datetime.utcnow()
    p = db.Project(name=name, upload_session_id=upload_session.id, project_type=b.project_type); s.add(p); s.flush()
    if b.project_type == "rfp":
        s.add(db.ChatSession(project_id=p.id))
    s.commit(); db.audit(s, p.id, "project_created", name)
    return {"id": p.id, "name": p.name, "upload_session_id": p.upload_session_id,
            "project_type": p.project_type, "created_at": p.created_at, "updated_at": p.updated_at}


@app.get("/api/v1/projects", dependencies=[Depends(auth)])
def list_projects(upload_session_id: Optional[str] = Query(None), project_type: Optional[Literal["reference", "rfp"]] = Query(None),
                  s=Depends(session)):
    query = s.query(db.Project)
    if upload_session_id:
        query = query.filter_by(upload_session_id=upload_session_id)
    if project_type:
        query = query.filter_by(project_type=project_type)
    return [{"id": p.id, "name": p.name, "status": p.status, "upload_session_id": p.upload_session_id,
             "project_type": p.project_type, "client_name": p.client_name,
             "created_at": p.created_at, "updated_at": p.updated_at}
            for p in query.order_by(db.Project.updated_at.desc())]


def knowledge_base_session_payload(s, upload):
    projects = s.query(db.Project).filter_by(upload_session_id=upload.id).order_by(db.Project.updated_at.desc()).all()
    references, rfps = [], []
    for project in projects:
        doc_rows = s.query(db.KbDocument.status).filter_by(project_id=project.id).all()
        document_statuses = [status for (status,) in doc_rows]
        if project.project_type == "reference":
            references.append({
                "id": project.id, "name": project.name, "status": project.status,
                "document_count": len(document_statuses),
                "indexed_count": sum(status == "ready" for status in document_statuses),
                "failed_count": sum(status == "failed" for status in document_statuses),
            })
        else:
            rfp_count = s.query(db.Document.id).filter_by(project_id=project.id).count()
            rfps.append({
                "id": project.id, "name": project.name, "client_name": project.client_name,
                "status": project.status, "document_count": rfp_count,
            })
    return {
        "id": upload.id, "name": upload.name, "knowledge_base_status": upload.knowledge_base_status,
        "created_at": upload.created_at, "updated_at": upload.updated_at,
        "reference_projects": references, "rfp_sub_sessions": rfps,
    }


@app.post("/api/v1/knowledge-base-sessions", dependencies=[Depends(auth)])
def create_knowledge_base_session(b: KnowledgeBaseSessionIn, s=Depends(session)):
    name = b.name.strip()
    if not name:
        raise HTTPException(400, "Knowledge Base Session name is required")
    upload = db.KnowledgeBaseSession(name=name, knowledge_base_status="empty")
    s.add(upload); s.commit()
    return {"id": upload.id, "name": upload.name, "knowledge_base_status": upload.knowledge_base_status,
            "created_at": upload.created_at, "updated_at": upload.updated_at}


@app.get("/api/v1/knowledge-base-sessions", dependencies=[Depends(auth)])
def list_knowledge_base_sessions(s=Depends(session)):
    sessions = s.query(db.KnowledgeBaseSession).order_by(db.KnowledgeBaseSession.updated_at.desc()).all()
    return [{
        "id": upload.id, "name": upload.name, "knowledge_base_status": upload.knowledge_base_status,
        "created_at": upload.created_at, "updated_at": upload.updated_at,
        "reference_project_count": s.query(db.Project).filter_by(upload_session_id=upload.id, project_type="reference").count(),
        "rfp_session_count": s.query(db.Project).filter_by(upload_session_id=upload.id, project_type="rfp").count(),
    } for upload in sessions]


@app.get("/api/v1/knowledge-base-sessions/current", dependencies=[Depends(auth)])
def get_current_knowledge_base_session(s=Depends(session)):
    upload = s.query(db.KnowledgeBaseSession).order_by(db.KnowledgeBaseSession.updated_at.desc()).first()
    if not upload:
        raise HTTPException(404, "Create a Knowledge Base Session first")
    return knowledge_base_session_payload(s, upload)


@app.get("/api/v1/knowledge-base-sessions/{session_id}", dependencies=[Depends(auth)])
def get_knowledge_base_session(session_id: str, s=Depends(session)):
    upload = s.get(db.KnowledgeBaseSession, session_id)
    if not upload:
        raise HTTPException(404, "Knowledge Base Session not found")
    return knowledge_base_session_payload(s, upload)


@app.post("/api/v1/knowledge-base-sessions/{session_id}/build", dependencies=[Depends(auth)])
def build_knowledge_base(session_id: str, s=Depends(session)):
    upload = s.get(db.KnowledgeBaseSession, session_id)
    if not upload:
        raise HTTPException(404, "Knowledge Base Session not found")
    docs = (
        s.query(db.KbDocument)
        .join(db.Project, db.Project.id == db.KbDocument.project_id)
        .filter(db.Project.upload_session_id == session_id, db.Project.project_type == "reference")
        .all()
    )
    if not docs:
        raise HTTPException(400, "Upload at least one reference document before building the Knowledge Base")
    retry_ids = []
    for document in docs:
        if (document.status in ("failed", "uploaded", "extracting", "indexing")
                and not kb_ingest.ingestion_in_progress(document.id)):
            document.status, document.error, document.chunk_count = "uploaded", None, 0
            s.query(db.KbChunk).filter_by(doc_id=document.id).delete()
            retry_ids.append(document.id)
    kb_ingest.update_session_status(s, session_id)
    s.commit()
    if retry_ids:
        for doc_id in retry_ids:
            search.delete_documents(COMPANY, doc_id=doc_id)
        kb_ingest.start_ingestion(retry_ids)
    return {"knowledge_base_status": upload.knowledge_base_status, "retrying_documents": len(retry_ids)}


def require_ready_knowledge_base(s, session_id: str):
    upload = s.get(db.KnowledgeBaseSession, session_id)
    if not upload:
        raise HTTPException(404, "Knowledge Base Session not found")
    if upload.knowledge_base_status != "ready":
        raise HTTPException(409, "Build the Knowledge Base and wait for all reference documents to finish indexing first")
    return upload


@app.post("/api/v1/knowledge-base-sessions/{session_id}/rfp-name-suggestion", dependencies=[Depends(auth)])
def suggest_rfp_session_name(session_id: str, file: UploadFile = File(...), s=Depends(session)):
    if not s.get(db.KnowledgeBaseSession, session_id):
        raise HTTPException(404, "Knowledge Base Session not found")
    filename = Path(file.filename or "").name
    extension = Path(filename).suffix.lower()
    if extension not in kb_ingest.ALLOWED_EXT:
        raise HTTPException(400, "Unsupported RFP document type")
    uploads_root = config.STORAGE_DIR / "uploads"
    uploads_root.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="rfp-name-", dir=uploads_root))
    path = staging / f"rfp{extension}"
    try:
        copy_upload_limited(file.file, path)
        from .parsing import parse_file
        chunks = parse_file(path)
        return suggest_names(filename, chunks)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


@app.post("/api/v1/knowledge-base-sessions/{session_id}/rfp-sessions", dependencies=[Depends(auth)])
def create_rfp_sub_session(
    session_id: str,
    name: str = Form(...),
    client_name: str = Form(""),
    files: list[UploadFile] = File(...),
    s=Depends(session),
):
    upload = require_ready_knowledge_base(s, session_id)
    name = name.strip()
    if not name:
        raise HTTPException(400, "RFP sub-session name is required")
    if not files:
        raise HTTPException(400, "Upload at least one client RFP document")
    accepted = []
    for file in files:
        filename = Path(file.filename or "").name
        extension = Path(filename).suffix.lower()
        if extension not in kb_ingest.ALLOWED_EXT:
            raise HTTPException(400, f"Unsupported RFP document type: {filename}")
        accepted.append((file, filename, extension))

    project = db.Project(
        name=name, client_name=client_name.strip() or None,
        upload_session_id=upload.id, project_type="rfp", status="processing",
    )
    s.add(project)
    s.flush()
    chat_session = db.ChatSession(project_id=project.id)
    s.add(chat_session)
    project_root = rfp_document_directory(project, project.id)
    try:
        project_root.mkdir(parents=True, exist_ok=True)
        for file, filename, extension in accepted:
            document = db.Document(project_id=project.id, filename=filename, storage_path="")
            s.add(document)
            s.flush()
            path = project_root / f"{document.id}{extension}"
            copy_upload_limited(file.file, path)
            document.storage_path = str(path)
        upload.updated_at = datetime.utcnow()
        s.commit()
    except Exception:
        s.rollback()
        shutil.rmtree(project_root, ignore_errors=True)
        raise
    db.audit(s, project.id, "rfp_session_created", name)
    service.start_processing(project.id)
    return {
        "id": project.id, "name": project.name, "client_name": project.client_name,
        "project_type": project.project_type, "upload_session_id": upload.id,
        "chat_session_id": chat_session.id, "created_at": project.created_at,
    }


@app.get("/api/v1/upload-sessions", dependencies=[Depends(auth)])
def list_upload_sessions(s=Depends(session)):
    return [{
        "id": upload.id, "name": upload.name, "created_at": upload.created_at, "updated_at": upload.updated_at,
        "project_count": s.query(db.Project).filter_by(upload_session_id=upload.id).count(),
        "knowledge_base_status": upload.knowledge_base_status,
    } for upload in s.query(db.UploadSession).order_by(db.UploadSession.updated_at.desc())]


@app.get("/api/v1/upload-sessions/current", dependencies=[Depends(auth)])
def get_current_upload_session(s=Depends(session)):
    upload = db.current_upload_session(s)
    s.commit()
    return {"id": upload.id, "name": upload.name, "created_at": upload.created_at, "updated_at": upload.updated_at}


@app.get("/api/v1/upload-sessions/{upload_session_id}", dependencies=[Depends(auth)])
def get_upload_session(upload_session_id: str, s=Depends(session)):
    upload = s.get(db.UploadSession, upload_session_id)
    if not upload:
        raise HTTPException(404, "Upload session not found")
    projects = s.query(db.Project).filter_by(upload_session_id=upload_session_id).order_by(db.Project.updated_at.desc()).all()
    return {
        "id": upload.id, "name": upload.name, "created_at": upload.created_at, "updated_at": upload.updated_at,
        "projects": [{"id": p.id, "name": p.name, "status": p.status} for p in projects],
    }


@app.get("/api/v1/projects/{pid}", dependencies=[Depends(auth)])
def get_project(pid: str, s=Depends(session)):
    p = project_or_404(s, pid); return {"id": p.id, "name": p.name, "status": p.status,
                                        "project_type": p.project_type, "client_name": p.client_name,
                                        "upload_session_id": p.upload_session_id,
                                        "instructions": p.instructions, "selected": p.selected}


@app.delete("/api/v1/projects/{pid}", dependencies=[Depends(auth)])
def delete_project(pid: str, s=Depends(session)):
    project = project_or_404(s, pid)
    if project.project_type == "reference":
        dependent_rfp_ids = [
            project_id for (project_id,) in s.query(db.Project.id)
            .filter_by(upload_session_id=project.upload_session_id, project_type="rfp").all()
        ] if project.upload_session_id else []
        began_deletion = service.begin_reference_project_deletion(pid, dependent_rfp_ids)
    else:
        began_deletion = service.begin_project_deletion(pid)
    if not began_deletion:
        raise HTTPException(409, "Project has active processing or generation; try deleting it again when the task finishes")
    try:
        return delete_project_data(pid, s)
    finally:
        service.end_project_deletion(pid)


def delete_project_data(pid: str, s):
    p = s.get(db.Project, pid)
    if not p:
        raise HTTPException(404, "Project not found")
    kb_docs = s.query(db.KbDocument).filter_by(project_id=pid).all()
    rfp_docs = s.query(db.Document).filter_by(project_id=pid).all()
    deliverables = s.query(db.Deliverable).filter_by(project_id=pid).all()

    for index in INDEXES:
        search.delete_documents(index, project_id=pid)

    kb_roots = [config.STORAGE_DIR / "knowledge_base", config.STORAGE_DIR / "kb"]
    upload_root = config.STORAGE_DIR / "uploads" / pid
    rfp_root = rfp_document_directory(p, pid)
    artifact_root = config.STORAGE_DIR / "artifacts" / pid
    for doc in kb_docs:
        remove_file_under(doc.storage_path, kb_roots)
    for doc in rfp_docs:
        remove_file_under(doc.storage_path, [upload_root, rfp_root])
    for item in deliverables:
        remove_file_under(item.file_path, [artifact_root])

    safe_name = re.sub(r"[^A-Za-z0-9]+", "_", p.name.strip()).strip("_")[:80] or "project"
    remove_project_directory(config.STORAGE_DIR / "knowledge_base", f"{safe_name}_{pid[:8]}")
    if p.project_type == "reference" and p.upload_session_id:
        reference_root = config.STORAGE_DIR / "knowledge_base" / f"kb_session_{p.upload_session_id}" / "reference_projects"
        remove_project_directory(reference_root, f"{safe_name}_{pid[:8]}")
    if p.project_type == "rfp":
        rfp_directory = rfp_sub_session_directory(p, pid)
        remove_project_directory(rfp_directory.parent, rfp_directory.name)
    remove_project_directory(config.STORAGE_DIR / "uploads", pid)
    remove_project_directory(config.STORAGE_DIR / "artifacts", pid)
    checkpoints.invalidate(pid)

    for model in (
        db.ChatMessage, db.ChatSession, db.KbChunk, db.KbDocument, db.Deliverable,
        db.RequirementResponse, db.Requirement, db.AgentExecution,
        db.Approval, db.Document,
    ):
        s.query(model).filter_by(project_id=pid).delete(synchronize_session=False)
    if p.project_type == "reference":
        kb_ingest.update_session_status(s, p.upload_session_id)
    s.query(db.AuditLog).filter_by(project_id=pid).delete(synchronize_session=False)
    s.delete(p)
    s.commit()
    db.audit(s, pid, "project_deleted", "Project and associated data deleted")
    events.clear(pid)
    return {"ok": True, "project_id": pid}


@app.delete("/api/v1/knowledge-base-sessions/{session_id}", dependencies=[Depends(auth)])
def delete_knowledge_base_session(session_id: str, s=Depends(session)):
    upload = s.get(db.KnowledgeBaseSession, session_id)
    if not upload:
        raise HTTPException(404, "Knowledge Base Session not found")
    project_ids = [
        project_id for (project_id,) in s.query(db.Project.id)
        .filter_by(upload_session_id=session_id).all()
    ]
    if not service.begin_projects_deletion(project_ids):
        raise HTTPException(409, "This Knowledge Base Session has active processing or generation. Try deleting it again when those tasks finish.")
    try:
        for project_id in project_ids:
            delete_project_data(project_id, s)
        s.delete(upload)
        s.commit()
        return {"ok": True, "session_id": session_id, "deleted_project_ids": project_ids}
    finally:
        service.end_projects_deletion(project_ids)


@app.post("/api/v1/projects/{pid}/upload-rfp", dependencies=[Depends(auth)])
def upload(pid: str, files: list[UploadFile] = File(...), s=Depends(session)):
    project = rfp_project_or_404(s, pid)
    if service.project_is_busy(pid): raise HTTPException(409, "Project processing is active; wait until it finishes before uploading more RFP files")
    out, uploads, skipped_entries = [], [], []
    for f in files:
        filename = f.filename or ""
        if Path(filename).suffix.lower() == ".zip":
            try:
                documents, skipped = read_project_zip(
                    io.BytesIO(read_upload_limited(f.file)), include_skipped=True
                )
                uploads.extend(documents)
                skipped_entries.extend(skipped)
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
        else:
            uploads.append((Path(filename).name, f.file))
    out.extend({"filename": filename, "result": "skipped", "detail": detail}
               for filename, detail in skipped_entries)
    for filename, content in uploads:
        ext = Path(filename).suffix.lower()
        if ext not in (".pdf", ".docx", ".pptx", ".xlsx", ".txt"):
            raise HTTPException(400, f"Unsupported file type: {filename}")
        d = db.Document(project_id=pid, filename=filename, storage_path="")
        s.add(d); s.flush()
        path = rfp_document_directory(project, pid) / f"{d.id}{ext}"; path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            if len(content) > MAX_UPLOAD_BYTES:
                raise HTTPException(413, "Each uploaded document must be 25 MB or smaller.")
            path.write_bytes(content)
        else:
            copy_upload_limited(content, path)
        d.storage_path = str(path); s.commit(); out.append({"id": d.id, "filename": d.filename})
    if not out:
        raise HTTPException(400, "No supported documents were uploaded.")
    db.audit(s, pid, "upload", ",".join(o["filename"] for o in out)); service.start_processing(pid)
    return out


@app.get("/api/v1/projects/{pid}/documents", dependencies=[Depends(auth)])
def documents(pid: str, s=Depends(session)):
    rfp_project_or_404(s, pid)
    return [{"id": d.id, "filename": d.filename, "status": d.status, "error": d.error, "uploaded_at": d.created_at, "version": d.version}
            for d in s.query(db.Document).filter_by(project_id=pid).order_by(db.Document.created_at.desc())]


@app.get("/api/v1/projects/{pid}/documents/{doc_id}/download", dependencies=[Depends(auth)])
def document_download(pid: str, doc_id: str, s=Depends(session)):
    rfp_project_or_404(s, pid)
    d = s.query(db.Document).filter_by(id=doc_id, project_id=pid).first()
    if not d or not Path(d.storage_path).is_file(): raise HTTPException(404, "File not found")
    return FileResponse(d.storage_path, filename=d.filename)


@app.get("/api/v1/projects/{pid}/documents/{doc_id}/details", dependencies=[Depends(auth)])
def document_details(pid: str, doc_id: str, s=Depends(session)):
    rfp_project_or_404(s, pid)
    d = s.query(db.Document).filter_by(id=doc_id, project_id=pid).first()
    if not d: raise HTTPException(404, "Document not found")
    try:
        context = service.get_selected_document_context(pid, doc_id)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return {"id": d.id, "filename": d.filename, "status": d.status, "uploaded_at": d.created_at, "extracted_text": context["content"]}


@app.get("/api/v1/projects/{pid}/documents/{doc_id}/preview", dependencies=[Depends(auth)])
def document_preview(pid: str, doc_id: str, s=Depends(session)):
    rfp_project_or_404(s, pid)
    d = s.query(db.Document).filter_by(id=doc_id, project_id=pid).first()
    if not d or not Path(d.storage_path).is_file(): raise HTTPException(404, "File not found")
    try:
        content = render_document_preview(Path(d.storage_path), d.filename)
    except ValueError:
        return FileResponse(d.storage_path, filename=d.filename, content_disposition_type="inline")
    return HTMLResponse(content, headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline';",
                                          "X-Content-Type-Options": "nosniff"})


@app.put("/api/v1/projects/{pid}/documents/{doc_id}/replace", dependencies=[Depends(auth)])
def replace_document(pid: str, doc_id: str, file: UploadFile = File(...), s=Depends(session)):
    project = rfp_project_or_404(s, pid)
    if service.project_is_busy(pid): raise HTTPException(409, "Project processing is active; wait until it finishes before replacing an RFP")
    d = s.query(db.Document).filter_by(id=doc_id, project_id=pid).first()
    if not d: raise HTTPException(404, "Document not found")
    filename = Path(file.filename or "").name
    ext = Path(filename).suffix.lower()
    if ext not in (".pdf", ".docx", ".pptx", ".xlsx", ".txt"):
        raise HTTPException(400, f"Unsupported file type: {filename}")
    root = rfp_document_directory(project, pid)
    root.mkdir(parents=True, exist_ok=True)
    version = (d.version or 1) + 1
    path = root / f"{d.id}_v{version}{ext}"
    copy_upload_limited(file.file, path)
    old_path = d.storage_path
    d.filename, d.storage_path, d.version = filename, str(path), version
    d.status, d.error = "uploaded", None
    s.commit()
    checkpoints.invalidate(pid)
    remove_file_under(old_path, [root, config.STORAGE_DIR / "uploads" / pid])
    db.audit(s, pid, "rfp_document_replaced", filename)
    service.start_processing(pid)
    return {"id": d.id, "filename": d.filename, "status": d.status}


@app.delete("/api/v1/projects/{pid}/documents/{doc_id}", dependencies=[Depends(auth)])
def remove_doc(pid: str, doc_id: str, s=Depends(session)):
    project = rfp_project_or_404(s, pid)
    if service.project_is_busy(pid): raise HTTPException(409, "Project processing is active; wait until it finishes before removing an RFP")
    d = s.query(db.Document).filter_by(id=doc_id, project_id=pid).first()
    if not d: raise HTTPException(404, "Document not found")
    s.query(db.ChatSession).filter_by(project_id=pid, selected_document_id=doc_id).update(
        {"selected_document_id": None}, synchronize_session=False)
    remove_file_under(d.storage_path, [config.STORAGE_DIR / "uploads" / pid, rfp_document_directory(project, pid)])
    s.delete(d); s.commit(); db.audit(s, pid, "document_removed", d.filename)
    checkpoints.invalidate(pid); service.start_processing(pid); return {"ok": True}


@app.get("/api/v1/projects/{pid}/analysis", dependencies=[Depends(auth)])
def analysis(pid: str, s=Depends(session)):
    rfp_project_or_404(s, pid); st = checkpoints.load(pid)
    return {"ready": bool(st.get("rfp")), "rfp": st.get("rfp"), "errors": st.get("errors", [])}


def save_requirement_edits(pid: str, state: dict, s):
    state["rfp"] = service.persist_requirements(s, pid, state["rfp"])
    state["extracted_requirements"] = state["rfp"]["requirements"]
    for key in ("retrieval", "requirement_mapping", "gap_analysis", "responses", "solution_architecture",
                "estimation", "wbs", "proposal", "validation_results"):
        state.pop(key, None)
    state["completed"] = ["rfp"] if "rfp" in state.get("completed", []) else []
    fingerprints = state.get("agent_fingerprints", {})
    state["agent_fingerprints"] = {"rfp": fingerprints["rfp"]} if "rfp" in fingerprints else {}
    state.pop("approval", None)
    state.pop("approval_status", None)
    s.commit()
    checkpoints.save(pid, state)


@app.post("/api/v1/projects/{pid}/requirements", dependencies=[Depends(auth)])
def add_requirement(pid: str, body: RequirementIn, s=Depends(session)):
    rfp_project_or_404(s, pid)
    if service.project_is_busy(pid):
        raise HTTPException(409, "Wait until active processing or generation finishes before editing requirements.")
    state = checkpoints.load(pid)
    if not state.get("rfp"):
        raise HTTPException(409, "RFP analysis is not ready.")
    description = body.description.strip()
    source_document = body.source_document.strip() or "User-added"
    key = stable_requirement_key(description, source_document)
    existing = s.query(db.Requirement).filter_by(project_id=pid, stable_key=key).first()
    if existing:
        raise HTTPException(409, "A requirement with this text and source already exists or was deleted.")
    item = {
        "description": description, "category": body.category.strip(), "priority": body.priority.strip(),
        "source_document": source_document, "page": body.page, "section": body.section,
    }
    reconciled = service.reconcile_requirement_ids([item], s.query(db.Requirement).filter_by(project_id=pid).all())[0]
    requirement = db.Requirement(
        project_id=pid, req_id=reconciled["id"], stable_key=key, retired=0,
        manual_override=True, manual_deleted=False, **item,
    )
    s.add(requirement)
    state["rfp"]["requirements"].append({**reconciled, "id": requirement.req_id})
    save_requirement_edits(pid, state, s)
    return {"requirement": state["rfp"]["requirements"][-1]}


@app.put("/api/v1/projects/{pid}/requirements/{req_id}", dependencies=[Depends(auth)])
def edit_requirement(pid: str, req_id: str, body: RequirementIn, s=Depends(session)):
    rfp_project_or_404(s, pid)
    if service.project_is_busy(pid):
        raise HTTPException(409, "Wait until active processing or generation finishes before editing requirements.")
    state = checkpoints.load(pid)
    item = next((row for row in state.get("rfp", {}).get("requirements", []) if row["id"] == req_id), None)
    requirement = s.query(db.Requirement).filter_by(project_id=pid, req_id=req_id, retired=0).first()
    if not item or not requirement:
        raise HTTPException(404, "Requirement not found.")
    item.update({
        "description": body.description.strip(), "category": body.category.strip(),
        "priority": body.priority.strip(), "source_document": body.source_document.strip(),
        "page": body.page, "section": body.section,
    })
    for field in ("description", "category", "priority", "source_document", "page", "section"):
        setattr(requirement, field, item[field])
    requirement.manual_override = True
    save_requirement_edits(pid, state, s)
    return {"requirement": item}


@app.delete("/api/v1/projects/{pid}/requirements/{req_id}", dependencies=[Depends(auth)])
def delete_requirement(pid: str, req_id: str, s=Depends(session)):
    rfp_project_or_404(s, pid)
    if service.project_is_busy(pid):
        raise HTTPException(409, "Wait until active processing or generation finishes before editing requirements.")
    state = checkpoints.load(pid)
    row = s.query(db.Requirement).filter_by(project_id=pid, req_id=req_id, retired=0).first()
    if not row:
        raise HTTPException(404, "Requirement not found.")
    row.manual_deleted, row.retired = True, 1
    state["rfp"]["requirements"] = [
        item for item in state.get("rfp", {}).get("requirements", []) if item["id"] != req_id
    ]
    s.query(db.RequirementResponse).filter_by(project_id=pid, req_id=req_id).delete(synchronize_session=False)
    save_requirement_edits(pid, state, s)
    return {"ok": True, "req_id": req_id}


@app.post("/api/v1/projects/{pid}/sessions", dependencies=[Depends(auth)])
def create_chat_session(pid: str, s=Depends(session)):
    rfp_project_or_404(s, pid)
    sess = db.ChatSession(project_id=pid)
    s.add(sess); s.commit()
    return {"id": sess.id, "project_id": pid, "created_at": sess.created_at, "updated_at": sess.updated_at}


@app.get("/api/v1/projects/{pid}/sessions", dependencies=[Depends(auth)])
def list_chat_sessions(pid: str, s=Depends(session)):
    rfp_project_or_404(s, pid)
    rows = s.query(db.ChatSession).filter_by(project_id=pid).order_by(db.ChatSession.updated_at.desc()).all()
    sessions = []
    for i, item in enumerate(rows):
        first = s.query(db.ChatMessage.content).filter_by(session_id=item.id, role="user").order_by(db.ChatMessage.created_at.asc()).first()
        title = first[0].strip().replace("\n", " ")[:48] if first and first[0].strip() else "New conversation"
        sessions.append({"id": item.id, "project_id": pid, "created_at": item.created_at, "updated_at": item.updated_at,
                         "title": f"Session {len(rows) - i} – {title}" if title != "New conversation" else title,
                         "selected_document_id": item.selected_document_id})
    return sessions


@app.delete("/api/v1/projects/{pid}/sessions/{session_id}", dependencies=[Depends(auth)])
def delete_chat_session(pid: str, session_id: str, s=Depends(session)):
    rfp_project_or_404(s, pid)
    sess = s.query(db.ChatSession).filter_by(id=session_id, project_id=pid).first()
    if not sess:
        raise HTTPException(404, "Chat session not found")
    s.query(db.ChatMessage).filter_by(session_id=session_id, project_id=pid).delete(synchronize_session=False)
    s.delete(sess)
    s.commit()
    db.audit(s, pid, "chat_session_deleted", session_id)
    return {"ok": True}


@app.get("/api/v1/sessions/{session_id}/messages", dependencies=[Depends(auth)])
def session_messages(session_id: str, s=Depends(session)):
    sess = s.get(db.ChatSession, session_id)
    if not sess:
        raise HTTPException(404, "Session not found")
    rows = s.query(db.ChatMessage).filter_by(session_id=session_id).order_by(db.ChatMessage.created_at.asc()).all()
    return [{"id": m.id, "role": m.role, "content": m.content, "sources": m.sources, "created_at": m.created_at} for m in rows]


@app.post("/api/v1/projects/{pid}/chat", dependencies=[Depends(auth)])
def chat(pid: str, b: ChatIn, s=Depends(session)):
    rfp_project_or_404(s, pid)
    if b.session_id:
        sess = s.query(db.ChatSession).filter_by(id=b.session_id, project_id=pid).first()
        if not sess:
            raise HTTPException(404, "Chat session not found")
    else:
        sess = s.query(db.ChatSession).filter_by(project_id=pid).order_by(db.ChatSession.created_at.desc()).first()
        if not sess:
            sess = db.ChatSession(project_id=pid)
            s.add(sess); s.flush()
    try:
        history = [
            {"role": message.role, "content": message.content}
            for message in s.query(db.ChatMessage).filter_by(session_id=sess.id, project_id=pid)
            .order_by(db.ChatMessage.created_at.asc()).all()
            if message.role in ("user", "assistant")
        ]
        answer, sources, mode = service.chat(
            pid, b.message, history, b.instructions, b.selected_deliverables, b.selected_document_id
        )
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    s.add(db.ChatMessage(session_id=sess.id, project_id=pid, role="user", content=b.message))
    s.add(db.ChatMessage(session_id=sess.id, project_id=pid, role="assistant", content=answer, sources=sources))
    sess.selected_document_id = b.selected_document_id
    sess.updated_at = datetime.utcnow()
    s.get(db.Project, pid).updated_at = datetime.utcnow()
    s.commit()
    # if the message sounds like "generate WBS and cost", the UI shows a confirm button (nothing is generated automatically)
    return {"session_id": sess.id, "answer": answer, "sources": sources, "mode": mode, "suggested_deliverables": service.suggest_deliverables(b.message)}


@app.post("/api/v1/projects/{pid}/rephrase", dependencies=[Depends(auth)])
def rephrase(pid: str, b: RephraseIn, s=Depends(session)):
    rfp_project_or_404(s, pid)
    if not b.instructions.strip(): raise HTTPException(400, "Enter instructions first")
    return service.rephrase(pid, b.instructions)      # never generates documents or changes selection


@app.post("/api/v1/projects/{pid}/plan", dependencies=[Depends(auth)])
def plan(pid: str, b: GenerateIn, s=Depends(session)):
    rfp_project_or_404(s, pid)
    try: return resolve_plan(b.selected_deliverables)
    except ValueError as e: raise HTTPException(400, str(e))


@app.post("/api/v1/projects/{pid}/generate", dependencies=[Depends(auth)])
def generate(pid: str, b: GenerateIn, s=Depends(session)):
    rfp_project_or_404(s, pid)
    if not b.generation_instructions.strip(): raise HTTPException(400, "Generation instructions are required")
    try: return service.start_generation(pid, b.selected_deliverables, b.generation_instructions, b.assumptions,
                                         selected_document_id=b.selected_document_id)
    except (ValueError, RuntimeError) as e: raise HTTPException(400, str(e))


@app.post("/api/v1/projects/{pid}/responses/prepare", dependencies=[Depends(auth)])
def prepare_responses(pid: str, s=Depends(session)):
    rfp_project_or_404(s, pid)
    try:
        return service.start_generation(pid, ["rfp_responses"], "", [], prepare_responses_only=True)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/v1/projects/{pid}/deliverables/{dtype}/regenerate", dependencies=[Depends(auth)])
def regenerate(pid: str, dtype: str, b: GenerateIn, s=Depends(session)):
    rfp_project_or_404(s, pid)
    try: return service.start_generation(pid, [dtype], b.generation_instructions, b.assumptions,
                                         selected_document_id=b.selected_document_id)   # reuses completed analysis from checkpoint
    except (ValueError, RuntimeError) as e: raise HTTPException(400, str(e))


@app.get("/api/v1/projects/{pid}/generation-status", dependencies=[Depends(auth)])
def status_sse(pid: str, s=Depends(session), last_event_id: Optional[str] = Header(None, alias="Last-Event-ID")):
    rfp_project_or_404(s, pid)
    try:
        initial_event_id = int(last_event_id) + 1 if last_event_id is not None else 0
    except ValueError:
        initial_event_id = 0

    async def stream():
        i, last_activity, last_heartbeat = initial_event_id, time.monotonic(), time.monotonic()
        while time.monotonic() - last_activity < 300:
            ev = events.since(pid, i)
            for e in ev:
                yield f"id: {e['i']}\ndata: {json.dumps(e, default=str)}\n\n"
                i += 1
                last_activity = time.monotonic()
                if e["type"] in ("done", "failed", "awaiting_approval"): return
            await asyncio.sleep(0.5)
            if time.monotonic() - last_heartbeat >= 15:
                yield ": heartbeat\n\n"
                last_heartbeat = time.monotonic()
    return StreamingResponse(stream(), media_type="text/event-stream")


@app.get("/api/v1/projects/{pid}/deliverables", dependencies=[Depends(auth)])
def deliverables(pid: str, s=Depends(session)):
    rfp_project_or_404(s, pid)
    validation_issues = failed_validation_checks(checkpoints.load(pid).get("validation_results"))
    return [{"id": d.id, "type": d.artifact_type, "label": DELIVERABLES[d.artifact_type]["label"], "description": DELIVERABLES[d.artifact_type]["desc"], "filename": d.filename,
             "status": d.status, "validation_status": d.validation_status, "validation_issues": validation_issues if d.validation_status == "issues_found" else [],
             "generated_at": d.generated_at, "error": d.error}
            for d in s.query(db.Deliverable).filter_by(project_id=pid)]


@app.delete("/api/v1/projects/{pid}/deliverables", dependencies=[Depends(auth)])
def clear_deliverables(pid: str, s=Depends(session)):
    rfp_project_or_404(s, pid)
    if service.project_is_busy(pid): raise HTTPException(409, "Wait until active processing or generation finishes before clearing deliverables")
    rows = s.query(db.Deliverable).filter_by(project_id=pid).all()
    root = config.STORAGE_DIR / "artifacts" / pid
    for row in rows:
        remove_file_under(row.file_path, [root])
        s.delete(row)
    s.commit()
    state = checkpoints.load(pid)
    state["generated_artifacts"] = []
    checkpoints.save(pid, state)
    events.clear(pid)
    db.audit(s, pid, "deliverables_cleared", f"{len(rows)} generated deliverable(s)")
    return {"ok": True, "cleared": len(rows)}


@app.get("/api/v1/projects/{pid}/deliverables/{did}/download", dependencies=[Depends(auth)])
def download(pid: str, did: str, s=Depends(session)):
    rfp_project_or_404(s, pid)
    d = s.query(db.Deliverable).filter_by(id=did, project_id=pid).first()      # project isolation
    if not d or not d.file_path or not Path(d.file_path).exists(): raise HTTPException(404, "File not found")
    return FileResponse(d.file_path, filename=d.filename)


@app.get("/api/v1/projects/{pid}/deliverables/{did}/preview", dependencies=[Depends(auth)])
def preview(pid: str, did: str, s=Depends(session)):
    rfp_project_or_404(s, pid)
    d = s.query(db.Deliverable).filter_by(id=did, project_id=pid).first()
    if not d or not d.file_path or not Path(d.file_path).exists(): raise HTTPException(404, "File not found")
    try:
        content = render_document_preview(Path(d.file_path), d.filename)
    except ValueError as e:
        raise HTTPException(415, str(e)) from e
    return HTMLResponse(content, headers={
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline';",
        "X-Content-Type-Options": "nosniff",
    })


@app.post("/api/v1/projects/{pid}/approvals", dependencies=[Depends(auth)])
def approve(pid: str, b: ApprovalIn, s=Depends(session)):
    rfp_project_or_404(s, pid)
    st = checkpoints.load(pid)
    if not b.approved or st.get("approval_status") != "pending": return {"resumed": False}
    if b.rate_overrides:
        overrides = {role: value.model_dump() for role, value in b.rate_overrides.items()}
        st["rate_overrides"] = {**st.get("rate_overrides", {}), **overrides}
        try:
            estimation, log = AGENTS["estimation"]().run(st)
        except Exception as exc:
            raise HTTPException(500, f"Could not apply rate overrides: {exc}") from exc
        st["estimation"] = estimation
        st["execution_logs"] = st.get("execution_logs", []) + [log]
    fingerprint = estimation_fingerprint(st.get("estimation") or {})
    st["approval"] = {"fingerprint": fingerprint}
    st["approval_status"] = "approved"
    s.add(db.Approval(
        project_id=pid, kind="generation", approved=1,
        note=json.dumps({"note": b.note, "rate_overrides": {
            role: value.model_dump() for role, value in b.rate_overrides.items()
        }, "fingerprint": fingerprint}),
    ))
    s.commit()
    checkpoints.save(pid, st)
    service.start_generation(pid, st["selected_deliverables"], st.get("generation_instructions", ""), st.get("approved_assumptions", []),
                             only_generators=True, selected_document_id=st.get("selected_document_id"))
    return {"resumed": True}


# =====================================================================================================
# DRAFT RESPONSES: human review (edit / approve / reject) of the evidence-backed answer to every requirement
# =====================================================================================================
def _response_rows(s, pid):
    reqs = {r.req_id: r for r in s.query(db.Requirement).filter_by(project_id=pid)}
    out = []
    for r in s.query(db.RequirementResponse).filter_by(project_id=pid):
        q = reqs.get(r.req_id)
        out.append({"req_id": r.req_id, "requirement": q.description if q else "", "category": q.category if q else "", "priority": q.priority if q else "",
                    "draft": r.draft, "edited": r.edited, "final": (r.edited or "").strip() or r.draft, "evidence": r.evidence or [],
                    "mapping_status": r.mapping_status, "needs_input": bool(r.needs_input), "status": r.status, "note": r.reviewer_note or "",
                    "draft_changed_since_approval": bool(r.draft_changed_since_approval)})
    return sorted(out, key=lambda x: x["req_id"])


@app.get("/api/v1/projects/{pid}/responses", dependencies=[Depends(auth)])
def list_responses(pid: str, s=Depends(session)):
    rfp_project_or_404(s, pid); items = _response_rows(s, pid)
    summary = responses.review_summary([{"review_status": i["status"], "needs_input": i["needs_input"]} for i in items])
    return {"items": items, "summary": summary}


@app.post("/api/v1/projects/{pid}/responses/{req_id}/suggestion", dependencies=[Depends(auth)])
def suggest_response(pid: str, req_id: str):
    try:
        return service.suggest_response(pid, req_id)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(503, str(e))


@app.put("/api/v1/projects/{pid}/responses/{req_id}", dependencies=[Depends(auth)])
def review_response(pid: str, req_id: str, b: ReviewIn, s=Depends(session)):
    rfp_project_or_404(s, pid)
    row = s.query(db.RequirementResponse).filter_by(project_id=pid, req_id=req_id).first()
    if not row: raise HTTPException(404, "Response not found. Generate the 'RFP Response Draft' first.")
    if b.status is not None and b.status not in ("draft", "approved", "rejected"): raise HTTPException(400, "status must be draft, approved or rejected")
    if b.edited is not None and b.edited.strip() != (row.edited or "").strip():
        row.edited = b.edited.strip() or None
        if b.status is None: row.status = "draft"                     # changed text must be approved again
    if b.note is not None: row.reviewer_note = b.note
    if b.status is not None:
        if b.status == "approved":
            ok, why = responses.can_approve(row.edited, row.draft)
            if not ok: raise HTTPException(400, why)
            row.draft_changed_since_approval = False
        row.status, row.reviewed_at = b.status, datetime.utcnow()
    s.commit(); db.audit(s, pid, "response_review", f"{req_id}: status={row.status}{' edited' if b.edited is not None else ''}")
    return {"ok": True, "status": row.status}


@app.get("/api/v1/projects/{pid}/execution-logs", dependencies=[Depends(auth)])
def logs(pid: str, s=Depends(session)):
    rfp_project_or_404(s, pid)
    return [{"agent": a.agent, "status": a.status, "mode": a.mode, "seconds": a.seconds, "at": a.created_at, "error": a.error} for a in s.query(db.AgentExecution).filter_by(project_id=pid)]
