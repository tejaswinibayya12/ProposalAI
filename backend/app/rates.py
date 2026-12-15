"""Evidence-backed rate and vendor-cost extraction for estimation."""
from __future__ import annotations

import re
from difflib import SequenceMatcher


_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_CURRENCY = r"(?:₹|\$|€|£|\bINR\b|\bUSD\b|\bEUR\b|\bGBP\b)"
_CURRENCY_NAMES = {
    "₹": "INR", "$": "USD", "€": "EUR", "£": "GBP",
    "INR": "INR", "USD": "USD", "EUR": "EUR", "GBP": "GBP",
}
_RATE_HEADER = re.compile(r"\b(?:hourly\s+rate|rate\s+per\s+hour|rate\s*\(|^rate$|day\s+rate)\b", re.I)
_NON_RATE_HEADER = re.compile(r"\b(?:basis|cost|total|amount|fte|effort|duration|weeks|hours?)\b", re.I)
_NON_ROLE = re.compile(r"\b(?:fte|weeks?|duration|cost|total|amount|effort|hours?|estimate|quantity)\b", re.I)
_RATE_SUFFIX = re.compile(r"^(?:(?:per\s+hour|per\s+hr|/\s*hr|/\s*hour|hourly))?\.?$", re.I)
_ALIASES = {
    "project manager": "Engagement Manager",
}


def _currency(text: str, fallback: str | None = None) -> str | None:
    for symbol in ("₹", "$", "€", "£"):
        if symbol in text:
            return _CURRENCY_NAMES[symbol]
    for code in ("INR", "USD", "EUR", "GBP"):
        if re.search(rf"\b{code}\b", text, re.I):
            return code
    return fallback


def _declared_currency(text: str) -> str | None:
    currencies = {
        _CURRENCY_NAMES[match.upper()] if match.upper() in _CURRENCY_NAMES else _CURRENCY_NAMES[match]
        for match in re.findall(r"₹|\$|€|£|\bINR\b|\bUSD\b|\bEUR\b|\bGBP\b", text, re.I)
    }
    return next(iter(currencies)) if len(currencies) == 1 else None


def _amount(text: str, fallback_currency: str | None = None) -> tuple[float, str | None] | None:
    match = re.search(
        rf"(?P<currency>{_CURRENCY})?\s*(?P<amount>{_NUMBER})\s*(?P<currency_after>\b(?:INR|USD|EUR|GBP)\b)?\s*(?P<suffix>per\s+hour|per\s+hr|/\s*hr|/\s*hour|hourly)?\s*\.?$",
        text.strip(),
        re.I,
    )
    if not match:
        return None
    currency = _currency(match.group("currency") or match.group("currency_after") or "", fallback_currency)
    return float(match.group("amount").replace(",", "")), currency


def _is_role_header(value: str) -> bool:
    return bool(re.fullmatch(r"\s*(?:role|job\s+title|resource)\s*", value, re.I))


def _is_rate_header(value: str) -> bool:
    return bool(_RATE_HEADER.search(value) and not _NON_RATE_HEADER.search(value.replace("rate", "")))


def _is_header_cell(value: str) -> bool:
    text = value.strip().lower()
    return (
        _is_role_header(text)
        or _is_rate_header(text)
        or bool(re.fullmatch(
            r"(?:basis\s*/\s*notes|rate\s+basis|description|service\s*/\s*vendor|service|vendor|"
            r"fte(?:\s+allocation)?|effort(?:\s*\([^)]*\))?|duration(?:\s*\([^)]*\))?|"
            r"weeks?|hours?|phase|work\s+package\s*/\s*activity|wbs\s+id|"
            r"dependency(?:\s*/\s*notes)?|notes?|(?:estimated\s+)?cost(?:\s*\([^)]*\))?|"
            r"total\s+vendor\s*/\s*platform|total\s+cost)",
            text,
            re.I,
        ))
    )


def _header_groups(text: str, key_header) -> list[tuple[list[str], list[list[str]]]]:
    """Extract simple tables where headers/data are either pipe rows or one cell per line."""
    groups: list[tuple[list[str], list[list[str]]]] = []
    lines = [line.strip() for line in text.replace("\r", "\n").split("\n") if line.strip()]

    pipe_rows = [line.split("|") for line in lines if "|" in line]
    pipe_rows = [[cell.strip() for cell in row] for row in pipe_rows]
    for i, header in enumerate(pipe_rows):
        if not any(key_header(cell) for cell in header):
            continue
        data = []
        for row in pipe_rows[i + 1:]:
            if len(row) == len(header) and not any(_is_header_cell(cell) for cell in row):
                data.append(row)
            elif any(key_header(cell) for cell in row):
                break
        groups.append((header, data))

    cells = lines
    for start, cell in enumerate(cells):
        if not key_header(cell):
            continue
        end = start
        while end < len(cells) and _is_header_cell(cells[end]):
            end += 1
        header = cells[start:end]
        if len(header) < 2:
            continue
        width = len(header)
        data = []
        cursor = end
        while cursor + width <= len(cells):
            row = cells[cursor:cursor + width]
            if any(_is_header_cell(value) for value in row):
                break
            data.append(row)
            cursor += width
        if data:
            groups.append((header, data))
    return groups


def _make_rate(role: str, amount: float, currency: str | None, evidence: dict) -> dict:
    return {
        "rate": amount,
        "currency": currency,
        "source": evidence.get("source") or "",
        "doc_id": evidence.get("doc_id"),
        "project_id": evidence.get("project_id"),
    }


def _rate_rows(evidence: dict) -> list[tuple[str, float, str | None]]:
    text = str(evidence.get("text") or "")
    found: list[tuple[str, float, str | None]] = []
    document_currency = _declared_currency(text)

    for header, rows in _header_groups(text, _is_role_header):
        role_index = next((i for i, cell in enumerate(header) if _is_role_header(cell)), None)
        rate_index = next((i for i, cell in enumerate(header) if _is_rate_header(cell)), None)
        if role_index is None or rate_index is None:
            continue
        header_currency = _currency(" ".join(header))
        for row in rows:
            if max(role_index, rate_index) >= len(row):
                continue
            role = row[role_index].strip()
            amount = _amount(row[rate_index], header_currency)
            if role and not _NON_ROLE.search(role) and amount:
                found.append((role, amount[0], amount[1]))

    # Also handle prose and compact rows ("Role: ₹1,800 per hour", "Role | 65", "Role 65").
    for part in re.split(r"[;\n]", text):
        line = part.strip().strip("#").strip()
        if not line or line.startswith("#"):
            continue
        if ":" in line:
            prefix, remainder = line.rsplit(":", 1)
            if re.search(r"\b(?:rate\s+card|hourly\s+rates?|rates?\s+per\s+hour)\b", prefix, re.I):
                line = remainder.strip()
        candidates: list[tuple[str, str]] = []
        if ":" in line:
            role, value = line.rsplit(":", 1)
            candidates.append((role, value))
        if "|" in line:
            cells = [cell.strip() for cell in line.split("|")]
            if len(cells) == 2:
                candidates.append((cells[0], cells[1]))
        if not candidates:
            numbers = list(re.finditer(rf"(?<![\w.])(?:{_CURRENCY}\s*)?{_NUMBER}(?![\w.])", line, re.I))
            if len(numbers) == 1:
                match = numbers[0]
                candidates.append((line[:match.start()], line[match.start():]))
        for role, value in candidates:
            role = re.sub(r"^[#\s]+|[\s.]+$", "", role)
            if not role or not re.search(r"[A-Za-z]", role) or _NON_ROLE.search(role):
                continue
            if len(re.findall(rf"(?<![\w.]){_NUMBER}(?![\w.])", value)) > 1:
                continue
            parsed = _amount(value, document_currency)
            if parsed:
                found.append((role, parsed[0], parsed[1]))
                break
    return found


def parse_rates(
    evidence: list[dict],
    preferred_project_id: str | None = None,
    warnings: list[str] | None = None,
) -> dict[str, dict]:
    """Parse rate-card chunks and select one deterministic, provenance-carrying rate per role."""
    warnings = warnings if warnings is not None else []
    candidates: dict[str, list[tuple[str, str, dict]]] = {}
    ordered_evidence = sorted(
        (item for item in evidence if item.get("doc_type") == "rate"),
        key=lambda item: (
            0 if preferred_project_id and item.get("project_id") == preferred_project_id else 1,
            str(item.get("project_name") or "").casefold(),
            str(item.get("source") or "").casefold(),
            str(item.get("doc_id") or ""),
        ),
    )
    for item in ordered_evidence:
        for role, amount, currency in _rate_rows(item):
            key = role.casefold()
            row = _make_rate(role, amount, currency, item)
            if not any(candidate[2]["rate"] == amount and candidate[2]["currency"] == currency
                       and candidate[2]["project_id"] == row["project_id"] for candidate in candidates.get(key, [])):
                candidates.setdefault(key, []).append((role, str(item.get("project_name") or ""), row))

    rates: dict[str, dict] = {}
    for key, role_candidates in candidates.items():
        role_candidates.sort(key=lambda candidate: (
            0 if preferred_project_id and candidate[2].get("project_id") == preferred_project_id else 1,
            candidate[1].casefold(), candidate[2].get("source", "").casefold(),
            candidate[2].get("doc_id") or "",
        ))
        chosen = role_candidates[0]
        distinct = {(row["rate"], row["currency"]) for _, _, row in role_candidates}
        if len(distinct) > 1:
            descriptions = ", ".join(
                f"{project or row.get('project_id') or 'unknown project'}: {row['currency'] or 'currency unspecified'} {row['rate']:,.2f}"
                for _, project, row in role_candidates
            )
            warnings.append(f"Rate conflict for {chosen[0]}; selected deterministically from {chosen[1] or chosen[2].get('project_id') or 'unknown project'} ({descriptions}).")
        rates[chosen[0]] = chosen[2]
    return rates


def resolve_rate_role(role: str, rates: dict[str, dict]) -> str | None:
    """Resolve an estimated role only when exact, explicitly aliased, or a very close typo."""
    by_fold = {name.casefold(): name for name in rates}
    normalized = role.strip().casefold()
    if normalized in by_fold:
        return by_fold[normalized]
    alias = _ALIASES.get(normalized)
    if alias and alias.casefold() in by_fold:
        return by_fold[alias.casefold()]
    matches = [
        (SequenceMatcher(None, normalized, name.casefold()).ratio(), name)
        for name in rates
    ]
    if matches:
        score, name = max(matches)
        if score >= 0.94:
            return name
    return None


def parse_vendor_costs(evidence: list[dict]) -> dict:
    """Read vendor and infrastructure totals exclusively from vendor-tagged evidence."""
    vendor_total = 0.0
    infrastructure_total = 0.0
    currencies: set[str] = set()
    sources: set[str] = set()
    found_items = False

    for item in evidence:
        if item.get("doc_type") != "vendor":
            continue
        text = str(item.get("text") or "")
        is_service_header = lambda cell: cell.strip().casefold() in {"service", "vendor", "service / vendor"}
        for header, rows in _header_groups(text, is_service_header):
            cost_index = next((i for i, cell in enumerate(header) if re.search(r"\b(?:estimated\s+)?cost\b", cell, re.I)), None)
            service_index = next((i for i, cell in enumerate(header) if is_service_header(cell)), None)
            if cost_index is None or service_index is None:
                continue
            header_currency = _currency(" ".join(header))
            for row in rows:
                if max(cost_index, service_index) >= len(row):
                    continue
                label = " ".join(cell for cell in row if cell)
                if re.search(r"\btotal\b", label, re.I):
                    continue
                parsed = _amount(row[cost_index], header_currency)
                if not parsed:
                    continue
                value, currency = parsed
                if currency:
                    currencies.add(currency)
                if re.search(r"\b(?:cloud|infrastructure|hosting|compute|storage)\b", label, re.I):
                    infrastructure_total += value
                else:
                    vendor_total += value
                found_items = True
        sources.add(str(item.get("source") or ""))

    currency = next(iter(currencies)) if len(currencies) == 1 else None
    return {
        "vendor_cost": round(vendor_total, 2) if found_items else 0,
        "infrastructure_cost": round(infrastructure_total, 2) if found_items else 0,
        "currency": currency,
        "sources": sorted(source for source in sources if source),
    }
