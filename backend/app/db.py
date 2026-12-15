import uuid
from datetime import datetime
from sqlalchemy import create_engine, Column, String, Integer, Float, Text, DateTime, ForeignKey, JSON, Boolean, UniqueConstraint
from sqlalchemy.orm import declarative_base, sessionmaker, relationship
from . import config

engine = create_engine(config.DATABASE_URL, pool_pre_ping=True,
                       connect_args={"check_same_thread": False} if config.DATABASE_URL.startswith("sqlite") else {})
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
Base = declarative_base()
uid = lambda: uuid.uuid4().hex
now = datetime.utcnow


class _T:
    id = Column(String, primary_key=True, default=uid)
    created_at = Column(DateTime, default=now)
    updated_at = Column(DateTime, default=now, onupdate=now)


def _pid(): return Column(String, ForeignKey("projects.id"), index=True, nullable=False)


class UploadSession(_T, Base):
    __tablename__ = "upload_sessions"
    name = Column(String, nullable=False, default="Upload Session")
    owner = Column(String, default="local")
    knowledge_base_status = Column(String, nullable=False, default="empty")


KnowledgeBaseSession = UploadSession


class Project(_T, Base):
    __tablename__ = "projects"
    name = Column(String, nullable=False); owner = Column(String, default="local"); status = Column(String, default="created")
    upload_session_id = Column(String, ForeignKey("upload_sessions.id"), index=True)
    project_type = Column(String, nullable=True, default="rfp", index=True)
    client_name = Column(String)
    kb_index_pending = Column(Integer, nullable=False, default=0)
    instructions = Column(Text, default=""); selected = Column(JSON, default=list)
    documents = relationship("Document", cascade="all,delete-orphan")


class Document(_T, Base):
    __tablename__ = "documents"; project_id = _pid()
    filename = Column(String); storage_path = Column(String); version = Column(Integer, default=1)
    status = Column(String, default="uploaded"); error = Column(Text); page_count = Column(Integer)


class Requirement(_T, Base):
    __tablename__ = "requirements"; project_id = _pid()
    req_id = Column(String); stable_key = Column(String, index=True); retired = Column(Integer, nullable=False, default=0)
    manual_override = Column(Boolean, nullable=False, default=False)
    manual_deleted = Column(Boolean, nullable=False, default=False)
    description = Column(Text); category = Column(String); priority = Column(String)
    source_document = Column(String); page = Column(Integer); section = Column(String)


class AgentExecution(_T, Base):
    __tablename__ = "agent_executions"; project_id = _pid()
    agent = Column(String); status = Column(String); mode = Column(String); seconds = Column(Float); attempts = Column(Integer); error = Column(Text)


class Deliverable(_T, Base):
    __tablename__ = "deliverables"; project_id = _pid()
    artifact_type = Column(String); filename = Column(String); file_path = Column(String)
    generated_at = Column(DateTime, default=now); status = Column(String); validation_status = Column(String); error = Column(Text)


class RequirementResponse(_T, Base):
    """One draft answer per RFP requirement + the human review of it (edit / approve / reject). Reviewer work survives re-runs."""
    __tablename__ = "requirement_responses"; project_id = _pid()
    __table_args__ = (UniqueConstraint("project_id", "req_id", name="uq_response_project_req"),)
    req_id = Column(String, index=True)
    stable_key = Column(String, index=True)
    draft = Column(Text)                                    # AI draft (always kept as generated)
    draft_hash = Column(String)
    draft_changed_since_approval = Column(Boolean, nullable=False, default=False)
    edited = Column(Text)                                   # human-edited text; wins over the draft when present
    evidence = Column(JSON, default=list)                   # [{source, page, section}] - citations for the draft
    mapping_status = Column(String); needs_input = Column(Integer, default=0)
    status = Column(String, default="draft")                # draft | approved | rejected
    reviewer_note = Column(Text); reviewed_at = Column(DateTime)


class Approval(_T, Base):
    __tablename__ = "approvals"; project_id = _pid(); kind = Column(String); approved = Column(Integer); note = Column(Text)


class ChatSession(_T, Base):
    __tablename__ = "chat_sessions"; project_id = _pid(); selected_document_id = Column(String)


class ChatMessage(_T, Base):
    __tablename__ = "chat_messages"
    session_id = Column(String, ForeignKey("chat_sessions.id"), index=True); project_id = _pid()
    role = Column(String); content = Column(Text); sources = Column(JSON)


class KbDocument(_T, Base):
    """One file uploaded on the Upload (Knowledge Base) page."""
    __tablename__ = "kb_documents"
    project_id = Column(String, ForeignKey("projects.id"), index=True, nullable=True)
    filename = Column(String); storage_path = Column(String); version = Column(Integer, default=1)
    category = Column(String, default="past_proposal")      # past_proposal | client_document | case_study | rate_card | other
    doc_type_override = Column(String)
    detected_doc_type = Column(String)
    replaces_doc_id = Column(String)
    content_hash = Column(String, index=True)                # sha256 of the file -> detects duplicate uploads
    status = Column(String, default="uploaded")              # uploaded -> extracting -> indexing -> ready | failed
    error = Column(Text); chunk_count = Column(Integer, default=0)


class KbChunk(_T, Base):
    """Text chunks of a KB document. Kept in SQL as the source of truth so the vector index can be REBUILT
    into pgvector at any time (new embedding model, restored backup ...) with `python -m app.reindex` - no need to re-upload files."""
    __tablename__ = "kb_chunks"
    doc_id = Column(String, ForeignKey("kb_documents.id"), index=True)
    project_id = Column(String, ForeignKey("projects.id"), index=True, nullable=True)
    text = Column(Text); source = Column(String); page = Column(Integer); section = Column(String)
    doc_type = Column(String); category = Column(String)


class AuditLog(_T, Base):
    __tablename__ = "audit_logs"; project_id = Column(String, index=True)
    actor = Column(String); action = Column(String); detail = Column(Text)


def init_db():
    Base.metadata.create_all(engine)
    # Add columns for databases created by older versions. New installations get these via create_all.
    with engine.begin() as conn:
        for table in (
            "customers", "requirement_mappings", "gaps", "solution_architectures",
            "wbs_items", "cost_estimates", "proposals",
        ):
            conn.exec_driver_sql(f"DROP TABLE IF EXISTS {table}")
        if conn.dialect.name == "sqlite":
            project_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(projects)").fetchall()}
            upload_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(upload_sessions)").fetchall()}
            kb_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(kb_documents)").fetchall()}
            chunk_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(kb_chunks)").fetchall()}
            requirement_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(requirements)").fetchall()}
            response_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(requirement_responses)").fetchall()}
        else:
            from sqlalchemy import inspect
            inspector = inspect(conn)
            project_cols = {column["name"] for column in inspector.get_columns("projects")}
            upload_cols = {column["name"] for column in inspector.get_columns("upload_sessions")}
            kb_cols = {column["name"] for column in inspector.get_columns("kb_documents")}
            chunk_cols = {column["name"] for column in inspector.get_columns("kb_chunks")}
            session_cols = {column["name"] for column in inspector.get_columns("chat_sessions")}
            requirement_cols = {column["name"] for column in inspector.get_columns("requirements")}
            response_cols = {column["name"] for column in inspector.get_columns("requirement_responses")}
        if "knowledge_base_status" not in upload_cols:
            conn.exec_driver_sql("ALTER TABLE upload_sessions ADD COLUMN knowledge_base_status VARCHAR NOT NULL DEFAULT 'empty'")
        if "upload_session_id" not in project_cols:
            if conn.dialect.name == "sqlite":
                conn.exec_driver_sql("ALTER TABLE projects ADD COLUMN upload_session_id VARCHAR")
            else:
                conn.exec_driver_sql("ALTER TABLE projects ADD COLUMN upload_session_id VARCHAR REFERENCES upload_sessions(id)")
            conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_projects_upload_session_id ON projects(upload_session_id)")
        if "project_type" not in project_cols:
            conn.exec_driver_sql("ALTER TABLE projects ADD COLUMN project_type VARCHAR")
        if "client_name" not in project_cols:
            conn.exec_driver_sql("ALTER TABLE projects ADD COLUMN client_name VARCHAR")
        if "kb_index_pending" not in project_cols:
            conn.exec_driver_sql("ALTER TABLE projects ADD COLUMN kb_index_pending INTEGER NOT NULL DEFAULT 0")
        conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_projects_project_type ON projects(project_type)")
        if "project_id" not in kb_cols:
            if conn.dialect.name == "sqlite":
                conn.exec_driver_sql("ALTER TABLE kb_documents ADD COLUMN project_id VARCHAR")
            else:
                conn.exec_driver_sql("ALTER TABLE kb_documents ADD COLUMN project_id VARCHAR REFERENCES projects(id)")
            conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_kb_documents_project_id ON kb_documents(project_id)")
        if "version" not in kb_cols:
            conn.exec_driver_sql("ALTER TABLE kb_documents ADD COLUMN version INTEGER DEFAULT 1")
        if "doc_type_override" not in kb_cols:
            conn.exec_driver_sql("ALTER TABLE kb_documents ADD COLUMN doc_type_override VARCHAR")
        if "detected_doc_type" not in kb_cols:
            conn.exec_driver_sql("ALTER TABLE kb_documents ADD COLUMN detected_doc_type VARCHAR")
        if "replaces_doc_id" not in kb_cols:
            conn.exec_driver_sql("ALTER TABLE kb_documents ADD COLUMN replaces_doc_id VARCHAR")
        if "stable_key" not in requirement_cols:
            conn.exec_driver_sql("ALTER TABLE requirements ADD COLUMN stable_key VARCHAR")
        if "retired" not in requirement_cols:
            conn.exec_driver_sql("ALTER TABLE requirements ADD COLUMN retired INTEGER NOT NULL DEFAULT 0")
        if "manual_override" not in requirement_cols:
            conn.exec_driver_sql("ALTER TABLE requirements ADD COLUMN manual_override BOOLEAN NOT NULL DEFAULT FALSE")
        if "manual_deleted" not in requirement_cols:
            conn.exec_driver_sql("ALTER TABLE requirements ADD COLUMN manual_deleted BOOLEAN NOT NULL DEFAULT FALSE")
        if "stable_key" not in response_cols:
            conn.exec_driver_sql("ALTER TABLE requirement_responses ADD COLUMN stable_key VARCHAR")
        if "draft_hash" not in response_cols:
            conn.exec_driver_sql("ALTER TABLE requirement_responses ADD COLUMN draft_hash VARCHAR")
        if "draft_changed_since_approval" not in response_cols:
            conn.exec_driver_sql(
                "ALTER TABLE requirement_responses ADD COLUMN draft_changed_since_approval BOOLEAN NOT NULL DEFAULT FALSE"
            )
        conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_requirements_stable_key ON requirements(stable_key)")
        conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_requirement_responses_stable_key ON requirement_responses(stable_key)")
        if "project_id" not in chunk_cols:
            if conn.dialect.name == "sqlite":
                conn.exec_driver_sql("ALTER TABLE kb_chunks ADD COLUMN project_id VARCHAR")
            else:
                conn.exec_driver_sql("ALTER TABLE kb_chunks ADD COLUMN project_id VARCHAR REFERENCES projects(id)")
            conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_kb_chunks_project_id ON kb_chunks(project_id)")
        if conn.dialect.name == "sqlite":
            session_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(chat_sessions)").fetchall()}
        if "selected_document_id" not in session_cols:
            conn.exec_driver_sql("ALTER TABLE chat_sessions ADD COLUMN selected_document_id VARCHAR")
    backfill_requirement_keys()
    backfill_upload_sessions()
    return migrate_project_types()


def backfill_requirement_keys():
    from .requirements import stable_requirement_key

    s = SessionLocal()
    try:
        requirements = s.query(Requirement).all()
        for requirement in requirements:
            if not requirement.stable_key:
                requirement.stable_key = stable_requirement_key(requirement.description, requirement.source_document)
        s.flush()
        for response in s.query(RequirementResponse).all():
            if not response.stable_key:
                requirement = s.query(Requirement).filter_by(
                    project_id=response.project_id, req_id=response.req_id
                ).first()
                response.stable_key = requirement.stable_key if requirement else stable_requirement_key(response.req_id, "")
            if response.draft and not response.draft_hash:
                import hashlib
                response.draft_hash = hashlib.sha256(response.draft.encode("utf-8")).hexdigest()
        s.commit()
    finally:
        s.close()


def current_upload_session(s):
    upload = s.query(UploadSession).order_by(UploadSession.updated_at.desc()).first()
    if upload is None:
        upload = UploadSession(name="Upload Session 1")
        s.add(upload)
        s.flush()
    return upload


def backfill_upload_sessions():
    s = SessionLocal()
    try:
        unassigned = s.query(Project).filter(Project.upload_session_id.is_(None)).all()
        if not unassigned:
            return
        upload = current_upload_session(s)
        for project in unassigned:
            project.upload_session_id = upload.id
        s.commit()
    finally:
        s.close()


def migrate_project_types():
    s = SessionLocal()
    pending_reindex = []
    try:
        legacy_projects = s.query(Project).filter(Project.project_type.is_(None)).all()
        for project in legacy_projects:
            kb_docs = s.query(KbDocument).filter_by(project_id=project.id).all()
            has_rfp_docs = s.query(Document.id).filter_by(project_id=project.id).first() is not None
            has_chat_history = s.query(ChatMessage.id).filter_by(project_id=project.id, role="user").first() is not None
            has_deliverables = s.query(Deliverable.id).filter_by(project_id=project.id).first() is not None

            if kb_docs and (has_rfp_docs or has_chat_history or has_deliverables):
                reference = Project(
                    name=f"{project.name} Reference Materials",
                    upload_session_id=project.upload_session_id,
                    project_type="reference",
                    kb_index_pending=1,
                )
                s.add(reference)
                s.flush()
                for document in kb_docs:
                    document.project_id = reference.id
                document_ids = [document.id for document in kb_docs]
                s.query(KbChunk).filter(KbChunk.doc_id.in_(document_ids)).update(
                    {"project_id": reference.id}, synchronize_session=False,
                )
                project.project_type = "rfp"
                pending_reindex.append(reference.id)
            elif kb_docs:
                project.project_type = "reference"
            else:
                project.project_type = "rfp"

        for upload in s.query(UploadSession).all():
            documents = (
                s.query(KbDocument.status)
                .join(Project, Project.id == KbDocument.project_id)
                .filter(Project.upload_session_id == upload.id, Project.project_type == "reference")
                .all()
            )
            statuses = [status for (status,) in documents]
            if not statuses:
                upload.knowledge_base_status = "empty"
            elif any(status in ("uploaded", "extracting", "indexing") for status in statuses):
                upload.knowledge_base_status = "building"
            elif any(status == "failed" for status in statuses):
                upload.knowledge_base_status = "failed"
            else:
                upload.knowledge_base_status = "ready"
        s.commit()
        return pending_reindex
    finally:
        s.close()


def clear_kb_index_pending(project_id: str):
    s = SessionLocal()
    try:
        project = s.get(Project, project_id)
        if project:
            project.kb_index_pending = 0
            s.commit()
    finally:
        s.close()


def audit(db, project_id, action, detail="", actor="local"):
    db.add(AuditLog(project_id=project_id, actor=actor, action=action, detail=detail)); db.commit()
