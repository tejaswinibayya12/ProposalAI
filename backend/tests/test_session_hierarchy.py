import importlib.util
import sys
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import config

db = sys.modules.get("app.db")
if db is None or not hasattr(db, "engine"):
    module_name = "app._session_hierarchy_db"
    spec = importlib.util.spec_from_file_location(module_name, Path(__file__).parent.parent / "app" / "db.py")
    db = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = db
    original_database_url = config.DATABASE_URL
    config.DATABASE_URL = "sqlite://"
    try:
        spec.loader.exec_module(db)
    finally:
        config.DATABASE_URL = original_database_url


def test_legacy_migration_splits_mixed_project_and_preserves_parent_associations(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    monkeypatch.setattr(db, "engine", engine)
    monkeypatch.setattr(db, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
    db.Base.metadata.create_all(engine)

    with engine.begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO upload_sessions (id, name, knowledge_base_status) VALUES (?, ?, ?)",
            ("kb-session", "Proposal Reference Library", "empty"),
        )
        connection.exec_driver_sql(
            "INSERT INTO projects (id, name, upload_session_id, project_type, kb_index_pending) VALUES (?, ?, ?, NULL, 0)",
            ("mixed", "MediCore", "kb-session"),
        )
        connection.exec_driver_sql(
            "INSERT INTO projects (id, name, upload_session_id, project_type, kb_index_pending) VALUES (?, ?, ?, NULL, 0)",
            ("reference-only", "Banking Solutions", "kb-session"),
        )
        connection.exec_driver_sql(
            "INSERT INTO projects (id, name, upload_session_id, project_type, kb_index_pending) VALUES (?, ?, ?, NULL, 0)",
            ("rfp-only", "Healthcare Platform", "kb-session"),
        )
        connection.exec_driver_sql(
            "INSERT INTO kb_documents (id, project_id, filename, storage_path, category, status) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("kb-doc", "mixed", "past-proposal.txt", "legacy/past-proposal.txt", "past_proposal", "ready"),
        )
        connection.exec_driver_sql(
            "INSERT INTO kb_documents (id, project_id, filename, storage_path, category, status) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("reference-doc", "reference-only", "banking.txt", "legacy/banking.txt", "past_proposal", "ready"),
        )
        connection.exec_driver_sql(
            "INSERT INTO kb_chunks (id, doc_id, project_id, text, source, category) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("chunk", "kb-doc", "mixed", "reference text", "past-proposal.txt", "past_proposal"),
        )
        connection.exec_driver_sql(
            "INSERT INTO documents (id, project_id, filename, storage_path, status) "
            "VALUES (?, ?, ?, ?, ?)",
            ("rfp-doc", "mixed", "client-rfp.txt", "legacy/client-rfp.txt", "ready"),
        )

    pending = db.migrate_project_types()
    with db.SessionLocal() as session:
        original = session.get(db.Project, "mixed")
        reference = session.query(db.Project).filter_by(name="MediCore Reference Materials").one()
        assert original.project_type == "rfp"
        assert reference.project_type == "reference"
        assert reference.upload_session_id == original.upload_session_id == "kb-session"
        assert reference.kb_index_pending == 1
        assert pending == [reference.id]
        assert session.get(db.KbDocument, "kb-doc").project_id == reference.id
        assert session.get(db.KbChunk, "chunk").project_id == reference.id
        assert session.get(db.Document, "rfp-doc").project_id == original.id
        assert session.get(db.Project, "reference-only").project_type == "reference"
        assert session.get(db.Project, "rfp-only").project_type == "rfp"
        assert session.get(db.UploadSession, "kb-session").knowledge_base_status == "ready"

    engine.dispose()


def test_unused_agent_output_tables_are_removed_by_schema_migration(monkeypatch):
    from sqlalchemy import inspect

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    monkeypatch.setattr(db, "engine", engine)
    monkeypatch.setattr(db, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
    db.Base.metadata.create_all(engine)

    db.init_db()

    tables = set(inspect(engine).get_table_names())
    assert not tables.intersection({
        "customers", "requirement_mappings", "gaps", "solution_architectures",
        "wbs_items", "cost_estimates", "proposals",
    })
    engine.dispose()
