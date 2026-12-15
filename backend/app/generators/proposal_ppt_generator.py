from pptx import Presentation
from pptx.util import Pt


def _slide(prs, title, lines):
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = title
    tf = s.placeholders[1].text_frame
    tf.clear()
    for i, ln in enumerate(lines[:8] or ["(none)"]):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.text = str(ln)[:300]
        p.font.size = Pt(18)


def generate(state, out_dir):
    from ..costing import compute_cost
    prs = Presentation()
    t = prs.slides.add_slide(prs.slide_layouts[0])
    t.shapes.title.text = f"Technical Proposal: {state['rfp']['project_name']}"
    t.placeholders[1].text = f"Prepared for {state['rfp']['customer_name']}"
    for name, text in state["proposal"]["sections"].items():
        _slide(prs, name, [ln for ln in text.split("\n") if ln.strip()])
    c = compute_cost(state["estimation"])
    cost_label = lambda amount, currency: f"{currency or 'UNSPECIFIED'} {amount:,.2f}"
    if c["missing_rates"]:
        total = "PRELIMINARY - incomplete"
    else:
        total = cost_label(c["final_cost"], c["currency"]) if c["currency_consistent"] and c["final_cost"] is not None else "NOT AGGREGATED (currency is mixed or unspecified)"
    currencies = sorted({r.get("currency") for r in c["rows"] if not r["rate_missing"] and r.get("currency")})
    currencies.extend(sorted({state["estimation"].get(key) for key in ("vendor_currency", "infrastructure_currency")
                              if state["estimation"].get(key) and state["estimation"].get(key) not in currencies}))
    currency_line = "Currencies: " + (", ".join(currencies) if currencies else "unspecified")
    _slide(prs, "Commercials", [f"Labour: {cost_label(c['labor_cost'], c['currency']) if c['labor_cost'] is not None else 'NOT AGGREGATED'}",
                                f"Vendor: {cost_label(c['vendor_cost'], state['estimation'].get('vendor_currency'))}",
                                f"Infrastructure: {cost_label(c['infrastructure_cost'], state['estimation'].get('infrastructure_currency'))}",
                                f"Contingency ({c['contingency_pct']}%): {cost_label(c['contingency'], c['currency']) if c['contingency'] is not None else 'NOT AGGREGATED'}",
                                f"Total: {total}", currency_line])
    p = out_dir / "Technical_Proposal.pptx"
    prs.save(p)
    return p
