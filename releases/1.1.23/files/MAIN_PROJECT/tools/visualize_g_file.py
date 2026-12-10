# -*- coding: utf-8 -*-
"""
Визуализация .G файла Optima: зоны P400 + траектории реза со стрелками направления.

Использование:
  python visualize_g_file.py                    # встроенный пример 409×605
  python visualize_g_file.py путь/к/файлу.G     # ваш файл

Результат: g_cut_visualization.svg / .html / .png рядом со скриптом.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import List, Tuple

SAMPLE_G = r"""
N01 P3000=409
N02 P3001=605
N03 P3002=0
N04 P3003=0
N05 P3004=0
N06 P3005=0
N07 P3006=1
N08 P3007=605*409*4
N09 P3008=1
N10 P3009=12
N11 P3010=31
N12 P3011=4
N13 P4001=0_485_120_120_79_79__K22________________________________
N14 P4002=120_485_120_120_79_79__K23________________________________
N15 P4003=240_485_120_120_79_79__K24________________________________
N16 P4004=0_365_120_120_79_79__K19________________________________
N17 P4005=120_365_120_120_79_79__K20________________________________
N18 P4006=240_365_120_120_79_79__K21________________________________
N19 P4007=0_243_122_122_80_80__K28________________________________
N20 P4008=122_243_122_122_80_80__K29________________________________
N21 P4009=244_243_122_122_80_80__K30________________________________
N22 P4010=0_121_122_122_80_80__K25________________________________
N23 P4011=122_121_122_122_80_80__K26________________________________
N24 P4012=244_121_122_122_80_80__K27________________________________
N25 P4013=0_0_409_121_328_79_OTXOD_________________________________
N26 P4014=366_243_43_122_18_55_OTXOD_________________________________
N27 P4015=366_121_43_122_18_55_OTXOD_________________________________
N28 P4016=360_485_49_120_18_54_OTXOD_________________________________
N29 P4017=360_365_49_120_18_54_OTXOD_________________________________

G17
G92 X0 Y0
G90
G00 X0.5 Y485
M03
M07
G01 X119.5 Y485
M08
G00 X120.5 Y485
M07
G01 X239.5 Y485
M08
G00 X240.5 Y485
M07
G01 X408.5 Y485
M08
G00 X0.5 Y365
M07
G01 X119.5 Y365
M08
G00 X120.5 Y365
M07
G01 X121.5 Y365
M08
G00 X122.5 Y365
M07
G01 X239.5 Y365
M08
G00 X240.5 Y365
M07
G01 X243.5 Y365
M08
G00 X244.5 Y365
M07
G01 X408.5 Y365
M08
G00 X0.5 Y243
M07
G01 X121.5 Y243
M08
G00 X122.5 Y243
M07
G01 X243.5 Y243
M08
G00 X244.5 Y243
M07
G01 X408.5 Y243
M08
G00 X120 Y485.5
M07
G01 X120 Y604.5
M08
G00 X240 Y485.5
M07
G01 X240 Y604.5
M08
G00 X120 Y365.5
M07
G01 X120 Y484.5
M08
G00 X240 Y365.5
M07
G01 X240 Y484.5
M08
G00 X122 Y243.5
M07
G01 X122 Y364.5
M08
G00 X122 Y0.5
M07
G01 X122 Y242.5
M08
G00 X244 Y243.5
M07
G01 X244 Y364.5
M08
G00 X244 Y0.5
M07
G01 X244 Y242.5
M08
M04
G90G00X10Y10Z0
M23
M24
M30
"""


def _f(s: str) -> float:
    return float(s.replace(",", "."))


def parse_sheet(text: str) -> Tuple[int, int]:
    sw = sh = 0
    m = re.search(r"P3000=(\d+)", text)
    if m:
        sw = int(m.group(1))
    m = re.search(r"P3001=(\d+)", text)
    if m:
        sh = int(m.group(1))
    return sw, sh


def parse_p400_zones(text: str, sh: int) -> List[dict]:
    zones = []
    for line in text.splitlines():
        m = re.match(r"N\d+\s+P4\d+=(.+)", line.strip())
        if not m:
            continue
        core = m.group(1).split("_")
        if len(core) < 6:
            continue
        x, y_p400, w, h = int(core[0]), int(core[1]), int(core[2]), int(core[3])
        tail = "_".join(core[6:]) if len(core) > 6 else ""
        label = tail.split("_")[0] if tail else ""
        if label.startswith("__"):
            label = label[2:]
        elif label.startswith("*"):
            label = label  # legacy: *__1 → *1 on old exports
        elif label.endswith("_OTXOD") or "OTXOD" in label:
            label = "OTXOD"
        else:
            # Иванов_K25 или K25 в хвосте P400
            parts = [x for x in tail.split("_") if x]
            if parts:
                if parts[-1].upper().startswith("K") and len(parts) >= 2:
                    label = "%s %s" % (parts[0], parts[-1])
                elif parts[-1].upper().startswith("K"):
                    label = parts[-1]
                elif parts[0].upper().startswith("K"):
                    label = parts[0]
                else:
                    label = tail.strip("_").split("_")[0] or tail
        layout_y = sh - y_p400 - h
        zones.append({"x": x, "y": layout_y, "w": w, "h": h, "label": label})
    return zones


def parse_cuts(text: str) -> List[Tuple[float, float, float, float]]:
    """Каждый рез: (x0,y0,x1,y1) в координатах стола (Y от нижнего края)."""
    cuts = []
    lines = [ln.strip() for ln in text.splitlines()]
    i = 0
    while i < len(lines):
        m0 = re.match(r"G00\s+X([\d.]+)\s+Y([\d.]+)", lines[i], re.I)
        if not m0:
            i += 1
            continue
        x0, y0 = _f(m0.group(1)), _f(m0.group(2))
        j = i + 1
        found = False
        while j < min(i + 6, len(lines)):
            if lines[j].upper() == "M07" and j + 1 < len(lines):
                m1 = re.match(r"G01\s+X([\d.]+)\s+Y([\d.]+)", lines[j + 1], re.I)
                if m1:
                    x1, y1 = _f(m1.group(1)), _f(m1.group(2))
                    cuts.append((x0, y0, x1, y1))
                    i = j + 2
                    found = True
                    break
            if re.match(r"G00\s+", lines[j], re.I):
                break
            j += 1
        if not found:
            i += 1
    return cuts


def machine_to_layout_y(my: float, sh: int) -> float:
    return sh - my


def arrow_marker_defs() -> str:
    return """
  <defs>
    <marker id="arr" viewBox="0 0 10 10" refX="8" refY="5"
            markerWidth="7" markerHeight="7" orient="auto-start-reverse">
      <path d="M 0 0 L 10 5 L 0 10 z" fill="#1976d2"/>
    </marker>
    <marker id="arrH" viewBox="0 0 10 10" refX="8" refY="5"
            markerWidth="6" markerHeight="6" orient="auto">
      <path d="M 0 0 L 10 5 L 0 10 z" fill="#d32f2f"/>
    </marker>
    <marker id="arrV" viewBox="0 0 10 10" refX="8" refY="5"
            markerWidth="6" markerHeight="6" orient="auto">
      <path d="M 0 0 L 10 5 L 0 10 z" fill="#388e3c"/>
    </marker>
  </defs>
"""


def render_svg(text: str, title: str = "G-file cut visualization") -> str:
    sw, sh = parse_sheet(text)
    zones = parse_p400_zones(text, sh)
    cuts = parse_cuts(text)

    pad = 48
    scale = 0.82
    W = sw * scale + pad * 2
    H = sh * scale + pad * 2 + 36

    def sx(x: float) -> float:
        return pad + x * scale

    def sy_layout(y_layout: float) -> float:
        return pad + 28 + y_layout * scale

    def sy_machine(my: float) -> float:
        return sy_layout(machine_to_layout_y(my, sh))

    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W:.0f}" height="{H:.0f}" '
        f'viewBox="0 0 {W:.0f} {H:.0f}">',
        arrow_marker_defs(),
        f'<rect x="0" y="0" width="{W}" height="{H}" fill="#1e1e1e"/>',
        f'<text x="{pad}" y="22" fill="#e0e0e0" font-family="Segoe UI,Arial,sans-serif" '
        f'font-size="14" font-weight="600">{title} — {sw}×{sh} мм, резов: {len(cuts)}</text>',
        f'<rect x="{sx(0)}" y="{sy_layout(0)}" width="{sw*scale}" height="{sh*scale}" '
        f'fill="#3a3a3a" stroke="#666" stroke-width="1"/>',
    ]

    for z in zones:
        x, y, w, h = z["x"], z["y"], z["w"], z["h"]
        is_waste = z["label"] == "OTXOD"
        fill = "#5c4a32" if is_waste else "#eceff1"
        stroke = "#8d6e63" if is_waste else "#455a64"
        parts.append(
            f'<rect x="{sx(x)}" y="{sy_layout(y)}" width="{w*scale}" height="{h*scale}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1"/>'
        )
        cx = sx(x + w / 2)
        cy = sy_layout(y + h / 2)
        lbl = z["label"] or "?"
        fs = max(8, min(13, min(w, h) * scale * 0.14))
        parts.append(
            f'<text x="{cx}" y="{cy}" text-anchor="middle" dominant-baseline="middle" '
            f'fill="#212121" font-family="Arial,sans-serif" font-size="{fs:.1f}" '
            f'font-weight="bold">{lbl}</text>'
        )
        parts.append(
            f'<text x="{cx}" y="{cy + fs + 2}" text-anchor="middle" '
            f'fill="#546e7a" font-family="Arial,sans-serif" font-size="{max(7, fs-2):.1f}">'
            f'{w}×{h}</text>'
        )

    for i, (x0, y0, x1, y1) in enumerate(cuts, 1):
        is_h = abs(y1 - y0) < 0.01
        is_v = abs(x1 - x0) < 0.01
        x0s, y0s = sx(x0), sy_machine(y0)
        x1s, y1s = sx(x1), sy_machine(y1)
        if is_h:
            color = "#64b5f6"
            marker = "url(#arrH)"
            lw = 2.2
        elif is_v:
            color = "#81c784"
            marker = "url(#arrV)"
            lw = 2.2
        else:
            color = "#ffb74d"
            marker = "url(#arr)"
            lw = 1.8
        parts.append(
            f'<line x1="{x0s}" y1="{y0s}" x2="{x1s}" y2="{y1s}" stroke="{color}" '
            f'stroke-width="{lw}" marker-end="{marker}" opacity="0.95"/>'
        )
        mx, my = (x0s + x1s) / 2, (y0s + y1s) / 2
        parts.append(
            f'<text x="{mx}" y="{my - 4}" text-anchor="middle" fill="{color}" '
            f'font-size="8" font-family="monospace">{i}</text>'
        )

    parts.append(
        f'<text x="{pad}" y="{H - 12}" fill="#9e9e9e" font-size="11" '
        f'font-family="Segoe UI,Arial,sans-serif">'
        f'Голубой ═ горизонталь (→) · Зелёный │ вертикаль (↑ на экране = к верху листа) · '
        f'Номер = порядок реза в G-коде</text>'
    )
    parts.append("</svg>")
    return "\n".join(parts)


def main() -> int:
    text = SAMPLE_G
    if len(sys.argv) > 1:
        text = Path(sys.argv[1]).read_text(encoding="utf-8", errors="replace")
    out = Path(__file__).resolve().parent / "g_cut_visualization.svg"
    out.write_text(render_svg(text, "Z409×605 — направления резов"), encoding="utf-8")
    html = out.with_suffix(".html")
    html.write_text(
        f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>G cut visualization</title>
<style>body{{margin:0;background:#111;display:flex;justify-content:center;padding:16px}}
svg{{max-width:100%;height:auto;border:1px solid #333}}</style></head>
<body>{out.read_text(encoding="utf-8")}</body></html>""",
        encoding="utf-8",
    )
    print(str(out))
    print(str(html))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
