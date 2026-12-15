import re


def display_evidence(evidence: dict) -> str:
    """Human-readable citation label; the chunk ID remains the stable identity."""
    label = str(evidence.get("source") or "Unknown source")
    project_name = evidence.get("project_name")
    if project_name:
        label += f" ({project_name})"
    if evidence.get("page") is not None:
        label += f" p.{evidence['page']}"
    if evidence.get("section"):
        label += f" / {evidence['section']}"
    return label


def is_capability_evidence(evidence: dict) -> bool:
    if evidence.get("doc_type") == "client_requirement":
        return False
    section = str(evidence.get("section") or "").strip()
    heading = next(
        (line.lstrip("# ").strip() for line in str(evidence.get("text") or "").splitlines() if line.strip()),
        "",
    )
    return not any(re.match(r"^(?:assumptions?|risks?)\b", title, re.I) for title in (section, heading) if title)
