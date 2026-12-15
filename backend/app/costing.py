"""Deterministic financial calculations. The LLM never does arithmetic."""
import hashlib
import json

HOURS_PER_WEEK = 40


def estimation_fingerprint(est: dict) -> str:
    resources = sorted(
        (dict(resource) for resource in est.get("resources", [])),
        key=lambda resource: (
            str(resource.get("role") or "").casefold(),
            json.dumps(resource, sort_keys=True, default=str, separators=(",", ":")),
        ),
    )
    payload = {
        "missing_rates": sorted(str(role) for role in est.get("missing_rates", [])),
        "resources": resources,
    }
    encoded = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def labor_cost(person_weeks: float, hourly_rate: float) -> float:
    return round(person_weeks * HOURS_PER_WEEK * hourly_rate, 2)


def compute_cost(est: dict, contingency_pct: float | None = None) -> dict:
    pct = est.get("contingency_pct", 15.0) if contingency_pct is None else contingency_pct
    rows, missing, labor_total = [], [], 0.0
    currencies = set()
    for r in est.get("resources", []):
        rate = r.get("hourly_rate")
        if rate is None:
            missing.append(r["role"])
            cost = 0.0
        else:
            cost = labor_cost(r["person_weeks"], rate)
            currencies.add(r.get("currency"))
        labor_total += cost
        rows.append({**r, "labor_cost": cost, "rate_missing": rate is None})
    vendor = float(est.get("vendor_cost", 0) or 0)
    infra = float(est.get("infrastructure_cost", 0) or 0)
    if vendor:
        currencies.add(est.get("vendor_currency"))
    if infra:
        currencies.add(est.get("infrastructure_currency"))
    currency_consistent = len(currencies) <= 1 and None not in currencies
    currency = next(iter(currencies)) if len(currencies) == 1 and None not in currencies else ("MIXED" if len(currencies) > 1 else "UNSPECIFIED")
    labor_currencies = {r.get("currency") for r in rows if not r["rate_missing"]}
    labor_cost_total = round(labor_total, 2) if len(labor_currencies) <= 1 and None not in labor_currencies else None
    direct = round(labor_total + vendor + infra, 2) if currency_consistent else None
    contingency = round(direct * pct / 100, 2) if direct is not None else None
    final = round(direct + contingency, 2) if direct is not None else None
    return {"rows": rows, "labor_cost": labor_cost_total, "vendor_cost": vendor,
            "infrastructure_cost": infra, "direct_cost": direct, "contingency_pct": pct,
            "contingency": contingency, "final_cost": final,
            "missing_rates": missing, "currency": currency, "currency_consistent": currency_consistent}
