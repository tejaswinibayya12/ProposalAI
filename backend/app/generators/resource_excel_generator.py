from .common import xlsx_sheets
from ..costing import compute_cost


def generate(state, out_dir):
    c = compute_cost(state["estimation"])
    rows = [[r["role"], r["person_weeks"], r.get("hourly_rate") if not r["rate_missing"] else "RATE MISSING",
             r.get("currency") or "UNSPECIFIED", r.get("rate_source") or "", r["labor_cost"]] for r in c["rows"]]
    return xlsx_sheets(out_dir / "Resource_Allocation.xlsx", {"Resources": (
        ["Role", "Person-Weeks", "Hourly Rate", "Currency", "Rate Source", "Labour Cost"], rows)})
