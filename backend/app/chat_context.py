import re
from copy import deepcopy


def _excerpt(text, query, max_chars):
    if len(text) <= max_chars:
        return text
    terms = [term for term in re.findall(r"[a-z0-9]{2,}", query.casefold()) if term]
    folded = text.casefold()
    positions = [folded.find(term) for term in terms if folded.find(term) >= 0]
    center = positions[0] if positions else 0
    start = max(0, min(len(text) - max_chars, center - max_chars // 3))
    return text[start:start + max_chars]


def prepare_chat_context(context, question, max_tokens=12000):
    prepared = deepcopy(context)
    selected = prepared.get("selected_document_context")
    if not selected:
        return prepared
    max_chars = int(max_tokens * 0.4 * 4)
    content = str(selected.get("content") or "")
    if len(content) <= max_chars:
        return prepared

    chunks = [chunk.strip() for chunk in re.split(r"\n\s*\n", content) if chunk.strip()]
    terms = set(re.findall(r"[a-z0-9]{2,}", question.casefold()))
    ranked = sorted(
        enumerate(chunks),
        key=lambda pair: (-len(terms & set(re.findall(r"[a-z0-9]{2,}", pair[1].casefold()))), pair[0]),
    )
    selected_chunks, used = [], 0
    for _, chunk in ranked:
        separator = 2 if selected_chunks else 0
        available = max_chars - used - separator
        if available <= 0:
            break
        excerpt = _excerpt(chunk, question, available) if len(chunk) > available else chunk
        selected_chunks.append((_, excerpt))
        used += len(excerpt) + separator
    selected["content"] = "\n\n".join(chunk for _, chunk in sorted(selected_chunks))
    return prepared
