import hashlib
import re
import unicodedata


def _normalize(value):
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


def stable_requirement_key(description, source_document):
    identity = f"{_normalize(description)}\0{_normalize(source_document)}"
    return hashlib.sha1(identity.encode("utf-8")).hexdigest()


def _field(requirement, name, default=None):
    return requirement.get(name, default) if isinstance(requirement, dict) else getattr(requirement, name, default)


def reconcile_requirement_ids(requirements, previous_requirements):
    existing_ids = {}
    highest_id = 0
    for requirement in previous_requirements:
        key = _field(requirement, "stable_key") or stable_requirement_key(
            _field(requirement, "description"), _field(requirement, "source_document")
        )
        req_id = str(_field(requirement, "req_id") or _field(requirement, "id") or "")
        match = re.fullmatch(r"REQ-(\d+)", req_id)
        if match:
            highest_id = max(highest_id, int(match.group(1)))
            existing_ids.setdefault(key, req_id)

    reconciled = []
    seen = set()
    for requirement in requirements:
        item = dict(requirement)
        key = item.get("stable_key") or stable_requirement_key(item.get("description"), item.get("source_document"))
        if key in seen:
            continue
        seen.add(key)
        item["stable_key"] = key
        if key not in existing_ids:
            highest_id += 1
            existing_ids[key] = f"REQ-{highest_id:03d}"
        item["id"] = existing_ids[key]
        reconciled.append(item)
    return reconciled
