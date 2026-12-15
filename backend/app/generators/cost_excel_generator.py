from .common import xlsx_sheets
from ..costing import compute_cost


def generate(state, out_dir):
    c = compute_cost(state["estimation"])
    labor = [[r["role"], r["person_weeks"], r.get("hourly_rate") if not r["rate_missing"] else "RATE MISSING",
              r.get("currency") or "UNSPECIFIED", r.get("rate_source") or "", r["labor_cost"]] for r in c["rows"]]
    summary = [
        ["Labour Cost", c["labor_cost"] if c["labor_cost"] is not None else "NOT AGGREGATED", c["currency"]],
        ["Vendor Cost", c["vendor_cost"], state["estimation"].get("vendor_currency") or "UNSPECIFIED"],
        ["Infrastructure Cost", c["infrastructure_cost"], state["estimation"].get("infrastructure_currency") or "UNSPECIFIED"],
        ["Direct Cost", c["direct_cost"] if c["direct_cost"] is not None else "NOT AGGREGATED", c["currency"]],
        [f"Contingency ({c['contingency_pct']}%)", c["contingency"] if c["contingency"] is not None else "NOT AGGREGATED", c["currency"]],
        ["Final Cost", c["final_cost"] if c["final_cost"] is not None else "NOT AGGREGATED", c["currency"]],
    ]
    notes = [[a] for a in state["estimation"].get("assumptions", [])] + [[f"Missing rate: {m}"] for m in c["missing_rates"]]
    return xlsx_sheets(out_dir / "Cost_Estimation.xlsx", {
        "Labour": (["Role", "Person-Weeks", "Hourly Rate", "Currency", "Rate Source", "Labour Cost"], labor),
        "Summary": (["Item", "Amount", "Currency"], summary), "Assumptions": (["Note"], notes)})
