"""Knowledge-base tests. Pure Python: SQLAlchemy / pydantic are stubbed so these run anywhere."""
import sys, types, tempfile, threading, time
from pathlib import Path


def _stub_db_and_search():
    """kb_ingest imports app.db (needs SQLAlchemy) - give it a stand-in for pure-function tests."""
    sys.modules.setdefault("app.db", types.ModuleType("app.db"))
    import app
    app.db = sys.modules["app.db"]


_stub_db_and_search()
from app.parsing import _chunks, _di_chunks, _flatten_tables, parse_pptx, parse_txt           # noqa: E402
from app.kb_ingest import tag_chunk                               # noqa: E402
from app.rates import parse_rates                                 # noqa: E402
from app.vectorstore import LocalStore                            # noqa: E402


def test_chunks_overlap_and_cover_everything():
    text = "".join(str(i % 10) for i in range(3000))
    ch = _chunks(text, "a.txt", 1, None)
    assert all(len(c["text"]) <= 1200 for c in ch)
    assert ch[0]["text"][-150:] == ch[1]["text"][:150]            # 150-char overlap
    assert ch[-1]["text"][-20:] == text[-20:]                     # nothing lost at the end
    assert _chunks("   ", "a", 1, None) == []                     # empty text -> no chunks
    assert len(_chunks("short", "a", 1, None)) == 1


def test_tagging_drives_the_right_agent():
    assert tag_chunk("Rate card: Developer 65 per hour", "past_proposal") == "rate"
    assert tag_chunk("We follow agile delivery with two-week sprints", "past_proposal") == "methodology"
    assert tag_chunk("Reference architecture: API gateway and microservices", "past_proposal") == "pattern"
    assert tag_chunk("Azure consumption is 4000 USD per month", "past_proposal") == "vendor" or tag_chunk("x per month", "other") == "vendor"
    assert tag_chunk("We built a portal for a hospital.", "past_proposal") == "capability"      # default for proposals
    assert tag_chunk("We built a portal for a hospital.", "case_study") == "case_study"


def test_client_documents_are_never_capability_evidence():
    # even if a past client RFP mentions a rate card or sprints, it stays "client_requirement"
    assert tag_chunk("The vendor must provide a rate card and agile sprints", "client_document") == "client_requirement"


def test_customer_rfp_uploaded_as_past_proposal_is_still_client_evidence():
    text = "Response Instructions\n1. Scope of Work\nThe vendor shall provide the listed services."
    assert tag_chunk(text, "past_proposal", filename="customer_rfp.docx") == "client_requirement"
    assert tag_chunk(text, "past_proposal", filename="old_submission.docx") == "client_requirement"
    assert tag_chunk("We delivered an analytics platform.", "past_proposal", filename="history.docx", doc_type_override="capability") == "capability"


def test_reindex_retags_existing_past_rfp_chunks():
    from types import SimpleNamespace
    from app.reindex import retag_document

    document = SimpleNamespace(filename="past_proposal.docx", category="past_proposal",
                               doc_type_override=None, detected_doc_type=None)
    chunks = [SimpleNamespace(text="Response Instructions\n1. Scope of Work\nThe vendor shall deliver it.", doc_type="capability")]

    retag_document(document, chunks)

    assert chunks[0].doc_type == "client_requirement"
    assert document.detected_doc_type == "client_requirement"

    overridden = SimpleNamespace(filename="past_proposal.docx", category="past_proposal",
                                 doc_type_override="capability", detected_doc_type=None)
    override_chunks = [SimpleNamespace(text="Response Instructions\n1. Scope of Work\nThe vendor shall deliver it.", doc_type="capability")]
    retag_document(overridden, override_chunks)
    assert override_chunks[0].doc_type == "capability"
    assert overridden.detected_doc_type == "client_requirement"


def test_rate_parser_reads_prose_and_table_rows():
    prose = {"doc_type": "rate", "source": "prose", "text": "Rate card in USD per hour: Project Manager 95; Solution Architect 130; Developer 65"}
    table = {"doc_type": "rate", "source": "table", "text": "Role | Rate\nProject Manager | 95\nQA Engineer | $55/hr\nUX Designer | 70 USD"}
    parsed_prose = parse_rates([prose])
    assert {role: row["rate"] for role, row in parsed_prose.items()} == {"Project Manager": 95.0, "Solution Architect": 130.0, "Developer": 65.0}
    assert parsed_prose["Project Manager"]["currency"] == "USD"
    r = parse_rates([table])
    assert r["Project Manager"]["rate"] == 95.0 and r["QA Engineer"]["rate"] == 55.0 and r["UX Designer"]["rate"] == 70.0


def test_local_store_search_delete_and_project_isolation():
    s = LocalStore()
    s.add("company-knowledge-index", [{"id": "1", "doc_id": "d1", "text": "azure kubernetes platform delivered", "source": "A.pdf"},
                                      {"id": "2", "doc_id": "d2", "text": "sap migration programme", "source": "B.pdf"}])
    assert [h["source"] for h in s.search("company-knowledge-index", "kubernetes on azure", None, 5)] == ["A.pdf"]
    s.delete("company-knowledge-index", doc_id="d1")
    assert s.search("company-knowledge-index", "kubernetes on azure", None, 5) == []
    s.add("customer-rfp-index", [{"id": "3", "project_id": "p1", "text": "single sign on required", "source": "r.pdf"}])
    assert s.search("customer-rfp-index", "single sign on", None, 5, project_id="p2") == []      # other project sees nothing
    assert len(s.search("customer-rfp-index", "single sign on", None, 5, project_id="p1")) == 1


def test_pptx_parser_reads_slides_and_tables():
    from pptx import Presentation
    prs = Presentation()
    sl = prs.slides.add_slide(prs.slide_layouts[5]); sl.shapes.title.text = "Delivery Approach"
    tb = sl.shapes.add_textbox(0, 0, 100, 100); tb.text_frame.text = "Two-week sprints with hypercare"
    with tempfile.TemporaryDirectory() as t:
        p = Path(t) / "past.pptx"; prs.save(p)
        ch = parse_pptx(p)
    assert ch and ch[0]["page"] == 1 and ch[0]["section"] == "Delivery Approach" and "sprints" in ch[0]["text"]


def test_txt_parser():
    with tempfile.TemporaryDirectory() as t:
        p = Path(t) / "a.txt"; p.write_text("hello world " * 200)
        assert len(parse_txt(p)) >= 2


DI_MD = """# Delivery Approach
We use two-week sprints.
<!-- PageBreak -->
## Rates
<table><tr><th>Role</th><th>Rate</th></tr><tr><td>Project Manager</td><td>$95/hr</td></tr><tr><td>Developer</td><td>65</td></tr></table>
Closing text."""


def test_document_intelligence_tables_become_pipe_rows():
    flat = _flatten_tables(DI_MD)
    assert "Project Manager | $95/hr" in flat and "<table>" not in flat and "PageBreak" not in flat


def test_document_intelligence_chunks_keep_page_and_heading():
    cut = DI_MD.index("<!-- PageBreak")
    ch = _di_chunks(DI_MD, [(1, 0, cut), (2, cut, len(DI_MD) - cut)], "x.pdf")
    assert ch[0]["page"] == 1 and ch[0]["section"] == "Delivery Approach"
    rates = [c for c in ch if c["page"] == 2 and "Project Manager | $95/hr" in c["text"]]
    assert rates and rates[0]["section"] == "Rates"
    assert _di_chunks("plain text only", [], "y.docx")[0]["page"] is None          # no page info -> still works


def test_rate_table_from_document_intelligence_is_parsed_end_to_end():
    chunk = [c for c in _di_chunks(DI_MD, [], "x.pdf") if "Project Manager" in c["text"]][0]
    rates = parse_rates([{"doc_type": "rate", "source": "x.pdf", "text": chunk["text"]}])
    assert rates["Project Manager"]["rate"] == 95.0 and rates["Developer"]["rate"] == 65.0


def test_ingestion_queue_does_not_schedule_a_document_twice(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    calls = []

    def ingest(doc_id):
        calls.append(doc_id)
        entered.set()
        assert release.wait(2)

    from app import kb_ingest
    monkeypatch.setattr(kb_ingest, "ingest_document", ingest)
    kb_ingest.start_ingestion(["restart-test-doc"])
    assert entered.wait(2)
    assert kb_ingest.ingestion_in_progress("restart-test-doc")
    kb_ingest.start_ingestion(["restart-test-doc"])
    release.set()
    deadline = time.monotonic() + 2
    while kb_ingest.ingestion_in_progress("restart-test-doc") and time.monotonic() < deadline:
        time.sleep(0.01)

    assert calls == ["restart-test-doc"]
    assert not kb_ingest.ingestion_in_progress("restart-test-doc")
