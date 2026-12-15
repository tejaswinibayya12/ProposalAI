"""
Draft RFP responses: pure helper logic (no LLM, no DB) so it can be unit-tested anywhere.

Rules that protect the customer from invented claims:
  * Every response must cite evidence that the Knowledge Retrieval agent really retrieved (citations are filtered against it).
  * UNSUPPORTED / CLARIFICATION_REQUIRED requirements never get a capability claim: they become an "[INPUT REQUIRED]" placeholder.
  * A requirement with no usable citation can never be shown as fully answered (needs_input = True).
  * Past client documents (doc_type "client_requirement") are never evidence of OUR capability (filtered by the caller).
"""
import re
from .evidence import display_evidence

PLACEHOLDER = "[INPUT REQUIRED] No verified company evidence was found for this requirement. A subject-matter expert must write or confirm the response."
NOT_APPLICABLE_ACK = "Acknowledged. This item describes a customer obligation or scope boundary and is not a company capability rating."
CLAIM_STATUSES = ("MATCHED", "PARTIALLY_MATCHED")


def _t(s: str) -> set:
    return set(re.findall(r"[a-z0-9]{4,}", (s or "").lower()))


def best_sentence(text: str, req_tokens: set, limit: int = 320) -> str:
    """The sentence of an evidence passage that overlaps most with the requirement (used by the local demo drafter)."""
    sents = [x.strip() for x in re.split(r"(?<=[.!?])\s+|\n+", text or "") if len(x.strip()) > 20] or [(text or "").strip()]
    top = max(sents, key=lambda x: len(req_tokens & _t(x)))
    return top[:limit].rstrip()


def cite(e: dict) -> dict:
    return {
        "source": e["source"], "chunk_id": e.get("chunk_id"), "doc_id": e.get("doc_id"),
        "project_id": e.get("project_id"), "project_name": e.get("project_name"),
        "display": display_evidence(e), "page": e.get("page"), "section": e.get("section"),
    }


def demo_drafts(inp: dict) -> dict:
    """Extractive drafts for LOCAL DEMO MODE (no LLM): quote the best supporting evidence sentence, never add claims."""
    out = []
    for r in inp["requirements"]:
        m = r.get("mapping") or {}
        status = m.get("status", "UNSUPPORTED")
        rt = _t(r["description"])
        if status == "NOT_APPLICABLE":
            out.append({"requirement_id": r["id"], "response": NOT_APPLICABLE_ACK, "evidence": [],
                        "mapping_status": status, "needs_input": False})
            continue
        source_ids = set(m.get("evidence_sources", []))
        pool = [
            e for e in r.get("evidence", inp.get("evidence", []))
            if e.get("doc_type") != "client_requirement" and e.get("chunk_id") in source_ids
        ]
        pool.sort(key=lambda e: -len(rt & _t(e["text"])))
        if status in CLAIM_STATUSES and pool:
            snip = best_sentence(pool[0]["text"], rt)
            if status == "MATCHED":
                text = f"We meet this requirement. {snip}"
            else:
                text = f"We partially meet this requirement. {snip} The remaining scope will be confirmed with our delivery leads."
            out.append({"requirement_id": r["id"], "response": text, "evidence": [cite(e) for e in pool[:2]],
                        "mapping_status": status, "needs_input": status == "PARTIALLY_MATCHED"})
        else:
            out.append({"requirement_id": r["id"], "response": PLACEHOLDER, "evidence": [], "mapping_status": status, "needs_input": True})
    return {"items": out}


def enforce_guardrails(out: dict, inp: dict) -> dict:
    """Deterministic checks applied to the LLM (or demo) output. Returns exactly one item per requirement, in RFP order."""
    by_id = {it["requirement_id"]: it for it in out.get("items", [])}
    items = []
    for r in inp["requirements"]:
        status = (r.get("mapping") or {}).get("status", "UNSUPPORTED")     # status always comes from the mapping step, never from the drafter
        mapped_ids = set((r.get("mapping") or {}).get("evidence_sources", []))
        known = {
            e["chunk_id"]: e for e in r.get("evidence", inp.get("evidence", []))
            if e.get("doc_type") != "client_requirement" and e.get("chunk_id")
        }
        it = by_id.get(r["id"]) or {}
        if status == "NOT_APPLICABLE":
            items.append({"requirement_id": r["id"], "response": NOT_APPLICABLE_ACK, "evidence": [],
                          "mapping_status": status, "needs_input": False})
            continue
        text = (it.get("response") or "").strip()
        cited_ids = {
            citation.get("chunk_id") for citation in it.get("evidence", [])
            if citation.get("chunk_id") in known and citation.get("chunk_id") in mapped_ids
        }
        cites = [cite(known[chunk_id]) for chunk_id in sorted(cited_ids)]
        if status in CLAIM_STATUSES and cites and text:
            needs = status == "PARTIALLY_MATCHED" or bool(it.get("needs_input"))
        else:                                                                # no claim without evidence
            text, cites, needs = PLACEHOLDER, [], True
        items.append({"requirement_id": r["id"], "response": text, "evidence": cites, "mapping_status": status, "needs_input": needs})
    return {"items": items}


def apply_overrides(items: list[dict], overrides: dict) -> list[dict]:
    """Merge human review work into the AI drafts. overrides = {req_id: {edited, status, note}}.
    Returns one row per requirement with the final text (human edit wins) and the review status."""
    rows = []
    for it in items:
        o = overrides.get(it["requirement_id"], {})
        edited = (o.get("edited") or "").strip()
        rows.append({**it, "final": edited or it["response"], "review_status": o.get("status") or "draft",
                     "reviewer_note": o.get("note") or "", "human_edited": bool(edited)})
    return rows


def review_summary(rows: list[dict]) -> dict:
    total = len(rows)
    c = lambda st: sum(1 for r in rows if r["review_status"] == st)
    return {"total": total, "approved": c("approved"), "rejected": c("rejected"), "draft": c("draft"),
            "needs_input": sum(1 for r in rows if r.get("needs_input") and r["review_status"] != "approved")}


def all_responses_approved(requirement_ids: list[str], statuses: dict[str, str]) -> bool:
    return bool(requirement_ids) and all(statuses.get(req_id) == "approved" for req_id in requirement_ids)


def can_approve(edited: str | None, draft: str) -> tuple[bool, str]:
    """Approval is the human's confirmation. It is blocked only while the answer is empty or still an [INPUT REQUIRED] placeholder."""
    text = (edited or "").strip() or (draft or "").strip()
    if not text:
        return False, "The response is empty."
    if "[INPUT REQUIRED]" in text:
        return False, "Replace the [INPUT REQUIRED] placeholder with the real answer before approving."
    return True, ""
