# ProposalAI - AI-Powered RFP & Proposal Response Accelerator

Nalora Forge AI Hackathon (Data & AI Service Line), December 2026 - Team ProposalAI.
Theme: *Business Functions - with Enterprise Knowledge AI*.

ProposalAI analyses a customer RFP, extracts and categorises the requirements, maps each one against the organisation's own knowledge
(past proposals, case studies, rate cards), finds the gaps, and drafts **evidence-backed answers with source references**.
A human reviews, edits and approves every answer before anything is submitted.

**Stack:** React 19 + Vite + Tailwind | FastAPI | LangGraph multi-agent orchestration | Azure OpenAI | Azure Whisper (audio transcription) | **PostgreSQL + pgvector** (database *and* vector search) | Azure AI Document Intelligence (optional, local parsers as fallback).

## Success criteria -> where it is implemented
| # | Success criterion (from the submission) | Implementation |
|---|---|---|
| 1 | Extract and categorise requirements from the RFP | `rfp` agent -> requirements with category (Functional / Non-Functional / Technical / ...), priority, source document, page, section |
| 2 | Map requirements to capabilities and historical proposals | `retrieval` agent (pgvector hybrid search) + `mapping` agent -> MATCHED / PARTIALLY_MATCHED / UNSUPPORTED / CLARIFICATION_REQUIRED, each citing evidence |
| 3 | Identify missing requirements, compliance gaps, areas needing input | `gap` agent: gaps + clarification questions |
| 4 | Evidence-backed draft responses with source references | `responses` agent: one answer per requirement, citations filtered against what was really retrieved; no capability claim without evidence |
| 5 | Consolidated coverage and gap analysis report | Deliverable **Coverage and Gap Analysis Report** (coverage by status, per-requirement detail, gaps, open questions) |
| 6 | Human review, editing and approval | **Review draft responses** panel: edit, approve, reject each answer; approval is blocked while an answer is empty or still an `[INPUT REQUIRED]` placeholder; edits survive re-runs; the exported **RFP Response Draft** shows what is approved and warns about the rest |

Beyond the brief: WBS, cost estimate (deterministic maths), resource plan, timeline, architecture diagram, proposal deck, executive summary and risk report are generated from the same analysis. Only the agents a selected deliverable needs are run.

## Quick start
```bash
# 1. Database: PostgreSQL 16 + pgvector (needs Docker)
docker compose up -d db

# 2. Backend
cd backend && python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env            # defaults already point at the Docker database; set Azure OpenAI and Whisper values as needed
uvicorn app.main:app --reload   # http://localhost:8000/docs   (creates all tables + pgvector indexes on startup)

# 3. Frontend (new terminal)
cd frontend && cp .env.example .env && npm install && npm run dev     # http://localhost:5173
```
Check `http://localhost:8000/api/v1/health`: `vector.ok` must be `true` and show a `pgvector_version`; `modes.transcription` shows whether Azure Whisper is configured.

**No Docker / no Postgres?** Set `DATABASE_URL=sqlite:///./storage/proposalai.db` and `VECTOR_BACKEND=local` in `.env` for the in-memory demo store.

The local `.env.example` sets `ENV=dev` and uses the development-only `APP_API_TOKEN=change-me`. Outside `ENV=dev`, startup requires a non-default `APP_API_TOKEN`. The UI asks for the token at sign-in and keeps it only in the browser session; it is not embedded in the Vite bundle or placed in URLs. A production deployment should put a real login/identity provider or an authenticated reverse proxy in front of the API rather than distributing a shared token to users.
RFP and Knowledge Base documents are limited to 25 MB per file.

## The two pages
1. **Upload (Knowledge Base)** - upload past proposals, past client documents, case studies, rate cards (PDF, DOCX, PPTX, XLSX, TXT; scans are OCR'd).
   `kb_ingest.py`: parse -> chunk -> tag (rate / methodology / vendor / pattern / case_study / capability / client_requirement) -> save chunks in SQL -> embed + index in pgvector.
   Duplicates are skipped by file hash. "Test the knowledge base" checks retrieval.
2. **Ask** - upload the client RFP, review the extracted requirements, then tick deliverables (e.g. *RFP Response Draft*, *Coverage and Gap Analysis Report*) or ask in the chat.
   After an *RFP Response Draft* run, the **Review draft responses** panel appears: edit, approve or reject each answer, then regenerate the document to get your edits in the file.
   Audio transcription is available through the authenticated API endpoint described below; the workspace does not currently have a microphone or audio-upload control.

### Azure Whisper transcription
Set `AZURE_WHISPER_DEPLOYMENT_NAME`, `AZURE_WHISPER_MODEL`, `AZURE_WHISPER_ENDPOINT`, `AZURE_WHISPER_API_KEY`, and `AZURE_WHISPER_API_VERSION` in `backend/.env`. The backend calls the Azure audio transcriptions REST route:
`{AZURE_WHISPER_ENDPOINT}/openai/deployments/{AZURE_WHISPER_DEPLOYMENT_NAME}/audio/transcriptions?api-version={AZURE_WHISPER_API_VERSION}`.
The deployment name selects the deployed model; `AZURE_WHISPER_MODEL` is deployment metadata. The Whisper API key is used only for that request. Chat and embeddings continue to use their separate `AZURE_OPENAI_*` settings. The authenticated endpoint is `POST /api/v1/transcriptions` with a multipart `file` field.

For a quick manual check after setting the Whisper key, submit a local audio file:
```bash
curl -X POST http://localhost:8000/api/v1/transcriptions \
  -H "Authorization: Bearer <APP_API_TOKEN>" \
  -F "file=@sample.wav"
```

## pgvector: how search works
`app/vectorstore.py` (`PgVectorStore`), called only through `app/search.py`.
* One table per index: `company_knowledge_index` (global knowledge base), `customer_rfp_index` (the client RFP, **always filtered by `project_id`**), `proposal_evidence_index`.
  Columns: `content`, `embedding vector(N)`, a generated `tsv` full-text column, `source`, `page`, `section`, `doc_type`, `category`.
* **Hybrid search**: nearest-neighbour ranking on the embedding (`<=>` cosine) + full-text ranking (`ts_rank` over an OR query, so long requirement sentences still match),
  merged with Reciprocal Rank Fusion.
* **Indexes**: HNSW on the knowledge-base table, GIN on `tsv`, btree on `doc_id` / `project_id`. The per-project RFP table is scanned exactly (a filtered ANN search can return too few rows).
* **Embeddings are optional**: with no `AZURE_OPENAI_EMBEDDING_DEPLOYMENT`, chunks are stored without vectors and search is full-text only. For `text-embedding-3-*` deployments, `EMBEDDING_DIMENSIONS` is sent to Azure so generated vectors match the pgvector schema. Add the deployment later and run `python -m app.reindex`.
  If the embedding service errors at query time, search falls back to full-text instead of failing.
* A connection pool (`psycopg_pool`) is shared by all requests; the SQL tables of the app (SQLAlchemy) use the same Postgres.

### Maintenance
```bash
python -m app.search               # create tables / indexes (also runs when the API starts; safe to repeat)
python -m app.reindex              # re-embed every stored knowledge-base chunk (new Postgres, embeddings switched on ...)
python -m app.reindex --rebuild    # drop + recreate the vector tables first: REQUIRED if EMBEDDING_DIMENSIONS changes
```
Chunk text is always kept in the SQL table `kb_chunks`, so the vector tables can be rebuilt at any time without re-uploading files.
If a table was built for a different vector size, startup stops with a message telling you to run `--rebuild`.
Embedding sizes above 2000 dimensions work, but skip the HNSW index (pgvector limit) and use exact scans.

### Migrating from the earlier Azure AI Search version
Azure AI Search support was removed. Remove `AZURE_SEARCH_*` from `.env` (an `azure` `VECTOR_BACKEND` is rejected), start Postgres, then run `python -m app.reindex`
to rebuild the vectors from your stored chunks.

## Text extraction: Azure AI Document Intelligence
Set `DOCINTEL_ENDPOINT` and `DOCINTEL_KEY` and PDF, DOCX, PPTX and XLSX are read with `prebuilt-layout` (OCR, tables, headings, page numbers). TXT is always local.
If the service is unset or a call fails, the local parsers (PyMuPDF + Tesseract, python-docx, python-pptx, openpyxl) are used. Use an S0 resource: the free F0 tier reads only 2 pages per file.

## Safety rules
* Past **client documents** are tagged `client_requirement` and are never evidence of company capability.
* A response may cite only evidence that was actually retrieved. `UNSUPPORTED` / `CLARIFICATION_REQUIRED` requirements get an `[INPUT REQUIRED]` placeholder, never an invented claim.
* Rates come only from rate-card evidence; money maths is plain Python (`costing.py`); roles without a rate are flagged and need approval.
* Use only synthetic or public data in the hackathon (Techwave AI Policy). Treat the Upload page as admin-only: past client documents are confidential.

## Local demo mode (honest behaviour)
Without Azure OpenAI the UI shows an amber banner and agents use clearly labelled heuristics (regex requirement extraction, keyword-overlap mapping, extractive answers) over what you uploaded
(or a tiny **synthetic** sample in `app/kb/` while the knowledge base is empty). No Azure call is made or implied.

## Tests
```bash
cd backend && pytest
pytest tests/test_transcription.py
```
The transcription test uses a generated WAV sample and a mocked Azure response. A live Azure test requires a valid `AZURE_WHISPER_API_KEY` and a deployed Whisper resource.
`test_pgvector.py` checks the SQL, ranking and isolation logic with a fake connection pool. To also test against a real database, point `PG_TEST_DSN` at a **throwaway** Postgres+pgvector database
(the test creates and drops the three index tables): `PG_TEST_DSN=postgresql://proposalai:proposalai@localhost:5432/proposalai_test pytest tests/test_pgvector.py`.
`test_pipeline.py` needs the full dependencies (pydantic, langgraph) and runs the agents end to end in demo mode.

## Layout
* `backend/app/agents/definitions/*.md` agent behaviour; `agents/implementations/*.py` agent code; `agents/registry.py`; `agents/base.py` BaseAgent (retries, schema validation, tool permissions).
* `backend/app/orchestration/` LangGraph state, graph, routing, checkpoints. `generators/` one independent generator per deliverable.
* `backend/app/responses.py` draft-response rules (guardrails, review merge, approval rule). `deliverables.py` maps each deliverable to the agents it needs.
* `backend/app/vectorstore.py`, `search.py`, `reindex.py`, `kb_ingest.py`, `parsing.py` knowledge base and search.
* `docker-compose.yml` + `docker/initdb/` PostgreSQL with pgvector.

## Known limits
Single static bearer token (`APP_API_TOKEN`; the browser prompts for it per session; use Entra ID / OIDC or an authenticated proxy for production), in-memory event bus and thread-based runs (use a queue / Redis for several instances),
no microphone/audio-upload control in the workspace (transcription is API-only), draw.io layout is a simple grid, OCR needs the `tesseract` binary, and the Docker password in `docker-compose.yml` is for local use only.
The pgvector code is covered by unit tests with a fake pool; run the integration test above against your own Postgres before relying on it.
