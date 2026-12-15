"""Application services: RFP processing, chat, rephrase, generation runs."""
import hashlib, json, threading
from pathlib import Path
from . import config, db, events, llm, responses, search
from .agents.registry import AGENTS
from .chat_context import prepare_chat_context
from .deliverables import AGENT_LABELS, AGENT_ORDER, AGENT_OUTPUT_KEYS, DELIVERABLES, agent_fingerprint, resolve_plan
from .costing import estimation_fingerprint
from .orchestration import checkpoints, nodes
from .orchestration.graph import run as run_graph
from .requirements import reconcile_requirement_ids, stable_requirement_key

nodes.OUT_ROOT = config.STORAGE_DIR / "artifacts"
_running: set[str] = set()
_processing: set[str] = set()
_deleting: set[str] = set()
_project_lock = threading.Lock()


def suggest_response_text(requirement: str, category: str, priority: str) -> str:
    system = (
        "You draft a concise candidate response for an RFP requirement when no company Knowledge Base evidence is available. "
        "Do not invent company capabilities, experience, certifications, systems, resources, rates, or timelines. "
        "Do not present unsupported facts or commitments as true. Give a natural, requirement-specific suggestion that clearly "
        "states the approach or capability needs confirmation by the proposal team before submission. "
        "Do not add labels, template markers, square-bracket placeholders, or facts not supplied. Return only the suggested response."
    )
    user = json.dumps(
        {"requirement": requirement, "category": category, "priority": priority},
        ensure_ascii=False,
    )
    try:
        suggestion = llm.text(system, user).strip()
    except llm.DemoMode as exc:
        raise RuntimeError("AI response suggestions require configured Azure OpenAI and are unavailable in demo mode.") from exc
    if not suggestion:
        raise RuntimeError("The language model returned an empty response suggestion.")
    return suggestion


def suggest_response(pid: str, req_id: str) -> dict:
    s = db.SessionLocal()
    try:
        project = s.get(db.Project, pid)
        if not project:
            raise LookupError("Project not found.")
        if project.project_type != "rfp":
            raise ValueError("Response suggestions are available only for RFP projects.")
        response = s.query(db.RequirementResponse).filter_by(project_id=pid, req_id=req_id).first()
        if not response:
            raise LookupError("Response draft not found. Prepare the response drafts first.")
        if response.evidence or not response.needs_input:
            raise ValueError("AI suggestions are available only for response drafts with no supporting evidence.")
        requirement = s.query(db.Requirement).filter_by(
            project_id=pid, req_id=req_id, retired=0, manual_deleted=False
        ).first()
        if not requirement:
            raise LookupError("Requirement not found.")
        values = (requirement.description, requirement.category or "Other", requirement.priority or "Unspecified")
    finally:
        s.close()
    return {"suggestion": suggest_response_text(*values), "mode": "azure-openai"}


def project_is_deleting(pid: str) -> bool:
    with _project_lock:
        return pid in _deleting


def project_is_busy(pid: str) -> bool:
    with _project_lock:
        return pid in _running or pid in _processing or pid in _deleting


def begin_project_deletion(pid: str) -> bool:
    with _project_lock:
        if pid in _running or pid in _processing or pid in _deleting:
            return False
        _deleting.add(pid)
        return True


def begin_reference_project_deletion(pid: str, dependent_rfp_ids: list[str]) -> bool:
    with _project_lock:
        if (pid in _running or pid in _processing or pid in _deleting
                or any(rfp_id in _running or rfp_id in _processing or rfp_id in _deleting
                       for rfp_id in dependent_rfp_ids)):
            return False
        _deleting.add(pid)
        return True


def begin_projects_deletion(project_ids: list[str]) -> bool:
    with _project_lock:
        if any(pid in _running or pid in _processing or pid in _deleting for pid in project_ids):
            return False
        _deleting.update(project_ids)
        return True


def end_project_deletion(pid: str) -> None:
    with _project_lock:
        _deleting.discard(pid)


def end_projects_deletion(project_ids: list[str]) -> None:
    with _project_lock:
        _deleting.difference_update(project_ids)


# ---------- RFP processing -------------------------------------------------
def persist_requirements(s, pid: str, rfp: dict) -> dict:
    rows = s.query(db.Requirement).filter_by(project_id=pid).all()
    by_key = {}
    for row in rows:
        if not row.stable_key:
            row.stable_key = stable_requirement_key(row.description, row.source_document)
        by_key.setdefault(row.stable_key, row)

    requirements = reconcile_requirement_ids(rfp.get("requirements", []), rows)
    persisted = []
    for item in requirements:
        row = by_key.get(item["stable_key"])
        if row and row.manual_deleted:
            continue
        if row and row.manual_override:
            for field in ("description", "category", "priority", "source_document", "page", "section"):
                item[field] = getattr(row, field)
        persisted.append(item)
    requirements = persisted
    active_keys = {item["stable_key"] for item in requirements}
    for key, row in by_key.items():
        if row.manual_override and not row.manual_deleted and key not in active_keys:
            requirements.append({
                "id": row.req_id, "stable_key": key, "description": row.description,
                "category": row.category, "priority": row.priority,
                "source_document": row.source_document, "page": row.page, "section": row.section,
            })
            active_keys.add(key)
    for key, row in by_key.items():
        row.retired = int(key not in active_keys)

    for item in requirements:
        row = by_key.get(item["stable_key"])
        if row is None:
            row = db.Requirement(project_id=pid, stable_key=item["stable_key"])
            s.add(row)
            by_key[item["stable_key"]] = row
        row.req_id = item["id"]
        row.stable_key = item["stable_key"]
        row.description = item["description"]
        row.category = item["category"]
        row.priority = item["priority"]
        row.source_document = item["source_document"]
        row.page = item.get("page")
        row.section = item.get("section")
        row.retired = 0
    rfp["requirements"] = requirements
    return rfp


def process_project(pid: str):
    """Parse all active documents -> index -> RFP Understanding agent. Runs in a background thread."""
    try:
        with db.SessionLocal() as s:
            project = s.get(db.Project, pid)
            docs = [
                {"id": doc.id, "storage_path": doc.storage_path}
                for doc in s.query(db.Document).filter_by(project_id=pid).all()
            ]
            upload_id = project.upload_session_id if project else None
            if project and docs:
                project.status = "processing"
                for doc in docs:
                    s.get(db.Document, doc["id"]).status = "extracting"
                s.commit()
            elif not docs:
                s.query(db.RequirementResponse).filter_by(project_id=pid).delete()
                if project:
                    project.status = "failed"
                s.commit()
        if not docs:
            checkpoints.invalidate(pid)
            search.delete_documents("customer-rfp-index", project_id=pid)
            return

        from .parsing import parse_file
        chunks = []
        for d in docs:
            try:
                parsed = [{**chunk, "doc_id": d["id"]} for chunk in parse_file(Path(d["storage_path"]))]
                chunks.extend(parsed)
                status, error = ("analyzing", None) if parsed else ("failed", "No readable text found.")
            except Exception as exc:
                status, error = "failed", str(exc)
            with db.SessionLocal() as s:
                doc = s.get(db.Document, d["id"])
                if doc:
                    doc.status, doc.error = status, error
                s.commit()
        if not chunks:
            with db.SessionLocal() as s:
                project = s.get(db.Project, pid)
                if project:
                    project.status = "failed"
                s.commit()
            return

        checkpoints.invalidate(pid)
        search.delete_documents("customer-rfp-index", project_id=pid)      # replace old chunks of this project (avoids duplicates)
        search.index_documents("customer-rfp-index", [{**c, "doc_type": "rfp"} for c in chunks], pid)
        with db.SessionLocal() as s:
            project = s.get(db.Project, pid)
            upload = s.get(db.UploadSession, upload_id) if upload_id else None
            knowledge_base_project_ids = [
                project_id for (project_id,) in s.query(db.Project.id)
                .filter_by(upload_session_id=upload_id, project_type="reference").all()
            ] if upload_id else []
            updated_at = upload.updated_at.isoformat() if upload and upload.updated_at else ""
        state = {
            "project_id": pid,
            "knowledge_base_session_id": upload.id if upload else "",
            "knowledge_base_project_ids": knowledge_base_project_ids,
            "knowledge_base_updated_at": updated_at,
            "uploaded_documents": chunks,
            "completed": [],
            "execution_logs": [],
            "errors": [],
        }
        try:
            out, log = AGENTS["rfp"]().run(state)
            with db.SessionLocal() as s:
                out = persist_requirements(s, pid, out)
                s.add(db.AgentExecution(project_id=pid, agent="rfp", status="ok", mode=log["mode"],
                                        seconds=log["seconds"], attempts=log["attempts"]))
                s.commit()
            state.update(rfp=out, extracted_requirements=out["requirements"], completed=["rfp"], execution_logs=[log],
                         customer_details={"name": out["customer_name"], "background": out["customer_background"]})
            state["agent_fingerprints"] = {"rfp": agent_fingerprint("rfp", state, {})}
            status = "ready"
        except Exception as exc:
            state["errors"] = [{"agent": "rfp", "error": str(exc)}]
            status = "failed"
            with db.SessionLocal() as s:
                s.add(db.AgentExecution(project_id=pid, agent="rfp", status="failed", error=str(exc)))
                s.commit()
        with db.SessionLocal() as s:
            for doc in s.query(db.Document).filter_by(project_id=pid, status="analyzing").all():
                doc.status = status
            project = s.get(db.Project, pid)
            if project:
                project.status = status
            s.commit()
        checkpoints.save(pid, state)
    finally:
        with _project_lock:
            _processing.discard(pid)


def start_processing(pid: str):
    with _project_lock:
        if pid in _deleting or pid in _processing or pid in _running:
            return
        _processing.add(pid)
    threading.Thread(target=process_project, args=(pid,), daemon=True).start()


# ---------- Chat -------------------------------------------------------------
def _context(pid: str, question: str, instructions="", selected=None, selected_document_id=None):
    st = checkpoints.load(pid)
    rfp = st.get("rfp")
    rfp_hits = search.search(question, "customer-rfp-index", pid, 5)
    s = db.SessionLocal()
    try:
        project = s.get(db.Project, pid)
        reference_ids = []
        if project and project.upload_session_id:
            reference_ids = [
                ref_id for (ref_id,) in s.query(db.Project.id)
                .filter_by(upload_session_id=project.upload_session_id, project_type="reference").all()
            ]
    finally:
        s.close()
    co_hits = search.search(question, "company-knowledge-index", top=4, project_ids=reference_ids)
    selected_doc = get_selected_document_context(pid, selected_document_id) if selected_document_id else None
    ctx = {"generation_instructions": instructions, "selected_deliverables": selected or [],
           "selected_document_context": selected_doc,
           "rfp_summary": {k: rfp[k] for k in ("customer_name", "project_name", "objectives", "scope", "constraints", "timeline", "budget")} if rfp else None,
           "requirements": (rfp or {}).get("requirements", [])[:60], "rfp_passages": rfp_hits, "company_evidence": co_hits}
    ctx = prepare_chat_context(ctx, question)
    sources = [{"source": h["source"], "page": h.get("page"), "section": h.get("section"), "score": h["score"]} for h in rfp_hits + co_hits]
    if selected_doc:
        sources.append({"source": selected_doc["filename"], "page": None, "section": "selected document", "score": 1.0})
    return ctx, sources


def get_selected_document_context(pid: str, document_id: str) -> dict:
    s = db.SessionLocal()
    try:
        kb = s.query(db.KbDocument).filter_by(id=document_id, project_id=pid).first()
        if kb:
            chunks = s.query(db.KbChunk).filter_by(doc_id=document_id, project_id=pid).order_by(db.KbChunk.id).all()
            return {"id": kb.id, "filename": kb.filename, "category": kb.category,
                    "content": "\n\n".join(chunk.text for chunk in chunks)}
        doc = s.query(db.Document).filter_by(id=document_id, project_id=pid).first()
        if not doc:
            raise ValueError("Selected document does not belong to this project.")
        state = checkpoints.load(pid)
        chunks = [c for c in state.get("uploaded_documents", []) if c.get("doc_id") == document_id]
        if not chunks:
            from .parsing import parse_file
            chunks = parse_file(Path(doc.storage_path))
        return {"id": doc.id, "filename": doc.filename, "category": "RFP",
                "content": "\n\n".join(c.get("text", "") for c in chunks)}
    finally:
        s.close()


def chat(pid: str, message: str, history: list[dict], instructions="", selected=None, selected_document_id=None):
    ctx, sources = _context(pid, message, instructions, selected, selected_document_id)
    system = ("You are ProposalAI, an assistant for RFP analysis and proposal preparation. Answer ONLY from the supplied RFP context and company evidence. "
              "Use the selected document context when one is supplied. "
              "If the information is not present, say so. Never invent company capabilities. Cite sources by document name and page/section.")
    user = f"CONTEXT:\n{json.dumps(ctx, default=str)}\n\nHISTORY:\n{json.dumps(history[-8:])}\n\nQUESTION: {message}"
    try:
        return llm.text(system, user), sources, "azure-openai"
    except llm.DemoMode:
        lines = [f"- {h['text'][:260]} ({h['source']}{', p.' + str(h['page']) if h.get('page') else ''})" for h in ctx["rfp_passages"][:4]]
        co = [f"- {h['text'][:200]} ({h['source']})" for h in ctx["company_evidence"][:3]]
        if not ctx["rfp_summary"]:
            return "[LOCAL DEMO MODE - no LLM] No analyzed RFP yet for this project.", [], "local-demo"
        body = (f"[LOCAL DEMO MODE - extractive answer, no LLM configured]\nProject: {ctx['rfp_summary']['project_name']} | Customer: {ctx['rfp_summary']['customer_name']} | "
                f"{len(ctx['requirements'])} requirements extracted.\n\nMost relevant RFP passages:\n" + ("\n".join(lines) or "- none found") +
                "\n\nRelevant company evidence:\n" + ("\n".join(co) or "- none found"))
        return body, sources, "local-demo"


KEYWORDS = {"rfp_responses": "rfp response|draft response|responses|answers", "rfp_report": "rfp analysis|analy", "mapping_report": "mapping|capabilit", "gap_report": "gap", "architecture": "architect|diagram",
            "wbs": "wbs|work breakdown", "resources": "resource", "timeline": "timeline|schedule", "cost": "cost|price|estimate|budget",
            "proposal_ppt": "proposal|powerpoint|deck|ppt", "exec_summary": "executive summary", "risk_report": "risk|assumption", "validation_report": "validation"}


GENERATE_WORDS = r"\b(generate|create|prepare|make|build|draft|produce|write|give me|i need|need a|need the)\b"


def suggest_deliverables(message: str) -> list[str]:
    """Chat -> documents: 'please prepare the WBS and cost estimate' -> ["wbs", "cost"]. Empty list for normal questions."""
    import re
    if not re.search(GENERATE_WORDS, message, re.I):
        return []
    return [d for d, rx in KEYWORDS.items() if re.search(rx, message, re.I)]


def rephrase(pid: str, original: str):
    import re
    st = checkpoints.load(pid); rfp = st.get("rfp") or {}
    system = ("Rewrite the user's proposal-generation instructions clearly and professionally. Preserve every requested item, remove ambiguity, "
              "ground it in the RFP context given, never add deliverables the user did not imply, and output only the rewritten instructions.")
    user = f"RFP: {json.dumps({k: rfp.get(k) for k in ('customer_name', 'project_name', 'objectives', 'scope')}, default=str)}\n\nORIGINAL:\n{original}"
    suggested = [d for d, rx in KEYWORDS.items() if re.search(rx, original, re.I)]
    try:
        return {"original": original, "rephrased": llm.text(system, user).strip(), "suggested_deliverables": suggested, "mode": "azure-openai"}
    except llm.DemoMode:
        names = [DELIVERABLES[d]["label"] for d in suggested]
        proj = rfp.get("project_name", "the uploaded RFP")
        txt = (f"Using the content of the RFP for {proj}, generate " + (", ".join(names) if names else "the requested deliverables") +
               ". Base all content strictly on the RFP requirements and verified company evidence, state assumptions explicitly, "
               f"and flag any missing information instead of inventing it.\n\nOriginal request: {original.strip()}")
        return {"original": original, "rephrased": txt, "suggested_deliverables": suggested, "mode": "local-demo (template, no LLM)"}


# ---------- Draft responses: human review ------------------------------------
def review_overrides(pid: str) -> dict:
    """Human edits / approvals {req_id: {edited, status, note}} - merged into the RFP Response Draft document."""
    s = db.SessionLocal()
    try:
        return {r.req_id: {"edited": r.edited, "status": r.status, "note": r.reviewer_note}
                for r in s.query(db.RequirementResponse).filter_by(project_id=pid)}
    finally:
        s.close()


def save_responses(s, pid: str, out: dict):
    """Store the AI drafts. A reviewer's edit / approval is NEVER overwritten by a re-run: only the AI draft, citations and
    mapping status are refreshed. Rows for requirements that no longer exist are removed."""
    requirements = {
        r.req_id: r.stable_key or stable_requirement_key(r.description, r.source_document)
        for r in s.query(db.Requirement).filter_by(project_id=pid)
    }
    existing = {r.stable_key or r.req_id: r for r in s.query(db.RequirementResponse).filter_by(project_id=pid)}
    keep = set()
    for it in out["items"]:
        req_id = it["requirement_id"]
        stable_key = requirements.get(req_id) or it.get("stable_key") or req_id
        keep.add(stable_key)
        row = existing.get(stable_key) or db.RequirementResponse(
            project_id=pid, req_id=req_id, stable_key=stable_key, status="draft"
        )
        draft = it["response"]
        draft_hash = hashlib.sha256(draft.encode("utf-8")).hexdigest()
        previous_hash = row.draft_hash or hashlib.sha256((row.draft or "").encode("utf-8")).hexdigest()
        if row.draft and previous_hash != draft_hash and row.status == "approved" and not (row.edited or "").strip():
            row.status = "draft"
            row.draft_changed_since_approval = True
        row.req_id, row.stable_key = req_id, stable_key
        row.draft, row.draft_hash = draft, draft_hash
        row.evidence, row.mapping_status, row.needs_input = it["evidence"], it["mapping_status"], int(it["needs_input"])
        s.add(row)
    for stable_key, row in existing.items():
        if stable_key not in keep:
            s.delete(row)
    s.commit()


# ---------- Generation -------------------------------------------------------
def start_generation(pid: str, selected: list[str], instructions: str, assumptions: list[str], only_generators=False,
                     selected_document_id=None, prepare_responses_only=False):
    with _project_lock:
        if pid in _deleting:
            raise RuntimeError("This project is being deleted.")
        if pid in _running:
            raise RuntimeError("A generation is already running for this project.")
    plan = resolve_plan(selected)
    agent_plan = ["rfp", "retrieval", "mapping", "responses"] if prepare_responses_only else plan["agents"]
    agent_labels = [AGENT_LABELS[agent] for agent in agent_plan]
    st = checkpoints.load(pid)
    if "rfp" not in st or not st.get("rfp"):
        raise ValueError("RFP analysis is not ready. Upload an RFP and wait for status Ready.")
    if not only_generators:
        st.pop("approval", None)
        st.pop("approval_status", None)
    s = db.SessionLocal()
    try:
        project = s.get(db.Project, pid)
        upload = s.get(db.UploadSession, project.upload_session_id) if project and project.upload_session_id else None
        reference_ids = []
        reference_project_names = {}
        if upload:
            if upload.knowledge_base_status == "building":
                raise ValueError("Wait for the shared Knowledge Base to finish indexing before generating a proposal.")
            if upload.knowledge_base_status == "failed":
                raise ValueError("Retry the failed reference-document indexing before generating a proposal.")
            references = s.query(db.Project.id, db.Project.name)
            references = references.filter_by(upload_session_id=upload.id, project_type="reference").all()
            reference_ids = [ref_id for ref_id, _ in references]
            reference_project_names = {
                ref_id: name for ref_id, name in references
            }
        knowledge_base_updated_at = upload.updated_at.isoformat() if upload and upload.updated_at else ""
        if not prepare_responses_only and "rfp_responses" in selected:
            requirement_ids = [
                row.req_id for row in s.query(db.Requirement).filter_by(
                    project_id=pid, retired=0, manual_deleted=False
                )
            ]
            response_statuses = {
                row.req_id: row.status for row in s.query(db.RequirementResponse).filter_by(project_id=pid)
            }
            if not responses.all_responses_approved(requirement_ids, response_statuses):
                raise ValueError("Prepare and approve every draft response before generating the RFP Response Draft.")
    finally:
        s.close()
    if selected_document_id:
        st["selected_document_context"] = get_selected_document_context(pid, selected_document_id)
    else:
        st.pop("selected_document_context", None)
    st.update(knowledge_base_project_ids=reference_ids, knowledge_base_project_names=reference_project_names,
              knowledge_base_updated_at=knowledge_base_updated_at,
              selected_deliverables=selected, generation_instructions=instructions, selected_document_id=selected_document_id, plan=agent_plan,
              prepare_responses_only=prepare_responses_only,
              approved_assumptions=assumptions, errors=[], fatal=False, review_overrides=review_overrides(pid))
    expected_fingerprints = {}
    for agent in AGENT_ORDER:
        expected_fingerprints[agent] = agent_fingerprint(agent, st, expected_fingerprints)
    old_fingerprints = st.get("agent_fingerprints", {})
    st["completed"] = [
        agent for agent in st.get("completed", [])
        if agent != "validation"
        and agent in expected_fingerprints
        and old_fingerprints.get(agent) == expected_fingerprints[agent]
        and st.get(AGENT_OUTPUT_KEYS[agent]) is not None
    ]
    st["agent_fingerprints"] = {
        agent: old_fingerprints[agent] for agent in st["completed"] if agent in old_fingerprints
    }
    if only_generators:
        st["completed"] = list(dict.fromkeys([
            *st.get("completed", []), *(agent for agent in plan["agents"] if agent != "validation")
        ]))
    events.reset(pid)
    events.emit(pid, "started", plan=agent_labels, selected=selected, reused=[a for a in agent_plan if a in st.get("completed", [])])
    with _project_lock:
        if pid in _deleting:
            raise RuntimeError("This project is being deleted.")
        if any(ref_id in _deleting for ref_id in reference_ids):
            raise RuntimeError("A selected reference project is being deleted.")
        if pid in _running:
            raise RuntimeError("A generation is already running for this project.")
        _running.add(pid)
    threading.Thread(target=_run, args=(pid, st), daemon=True).start()
    return {"agents": agent_plan, "labels": agent_labels}


def _run(pid, st):
    s = db.SessionLocal()
    try:
        final = run_graph(st)
        if final.get("rfp"):
            final["rfp"] = persist_requirements(s, pid, final["rfp"])
        for l in final.get("execution_logs", [])[-12:]:
            if not s.query(db.AgentExecution).filter_by(project_id=pid, agent=l["agent"], seconds=l["seconds"]).first():
                s.add(db.AgentExecution(project_id=pid, agent=l["agent"], status=l["status"], mode=l["mode"], seconds=l["seconds"], attempts=l["attempts"]))
        if not final.get("prepare_responses_only"):
            for a in final.get("generated_artifacts", []):
                s.query(db.Deliverable).filter_by(project_id=pid, artifact_type=a["deliverable"]).delete()
                s.add(db.Deliverable(project_id=pid, artifact_type=a["deliverable"], filename=a["filename"], file_path=a["file_path"],
                                     status=a["status"], validation_status=a["validation_status"], error=a.get("error")))
        if final.get("responses"):
            save_responses(s, pid, final["responses"])
        action = "prepare_responses" if final.get("prepare_responses_only") else "generate"
        db.audit(s, pid, action, ",".join(final.get("selected_deliverables", [])))
        s.commit()
        if final.get("errors"):
            events.emit(pid, "failed", errors=final["errors"])
        elif final.get("approval_status") == "pending":
            events.emit(pid, "awaiting_approval")
        else:
            events.emit(pid, "done")
    except Exception as e:
        events.emit(pid, "failed", errors=[{"error": str(e)}])
    finally:
        with _project_lock:
            _running.discard(pid)
        s.close()
