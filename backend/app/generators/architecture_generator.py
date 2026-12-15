from xml.sax.saxutils import quoteattr


def build_drawio(arch: dict) -> str:
    cells, edges, x, y, ids = [], [], 40, 40, {}
    for i, c in enumerate(arch["components"]):
        cid = f"c{i+2}"
        ids[c["name"]] = cid
        col, row = i % 3, i // 3
        label = f"{c['name']}\n({c.get('technology','')})"
        cells.append(f'<mxCell id="{cid}" value={quoteattr(label)} style="rounded=1;whiteSpace=wrap;html=1;fillColor=#dae8fc;strokeColor=#6c8ebf;" vertex="1" parent="1">'
                     f'<mxGeometry x="{x + col*240}" y="{y + row*140}" width="200" height="70" as="geometry"/></mxCell>')
    n = 0
    for f in arch.get("data_flows", []):
        s, t = ids.get(f.get("source")), ids.get(f.get("target"))
        if s and t:
            n += 1
            edges.append(f'<mxCell id="e{n}" value={quoteattr(f.get("description",""))} style="endArrow=classic;html=1;" edge="1" parent="1" source="{s}" target="{t}">'
                         f'<mxGeometry relative="1" as="geometry"/></mxCell>')
    body = "".join(cells + edges)
    return ('<mxfile host="proposalai"><diagram name="Solution Architecture" id="arch"><mxGraphModel dx="1000" dy="600" grid="1" gridSize="10">'
            f'<root><mxCell id="0"/><mxCell id="1" parent="0"/>{body}</root></mxGraphModel></diagram></mxfile>')


def generate(state, out_dir):
    p = out_dir / "Solution_Architecture.drawio"
    p.write_text(build_drawio(state["solution_architecture"]), encoding="utf-8")
    return p
