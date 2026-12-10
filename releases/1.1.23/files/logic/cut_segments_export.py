# -*- coding: utf-8 -*-
"""
Подготовка cut_segments для экспорта .G:
- один непрерывный проход на общей линии реза (без лишних остановок);
- обязательные резы по границе деталей с отходом (низ и право), не по краю листа.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict, List, Tuple

_MERGE_GAP_MM = 2.5
_SHEET_EDGE_EPS = 2.0


def _segment_type_norm(seg: Dict[str, Any]) -> str:
    if not isinstance(seg, dict):
        return ""
    t = seg.get("type")
    if t is None:
        return ""
    return str(t).strip().upper()


def _segment_key_normalized(seg: Dict[str, Any]) -> Tuple:
    def _r(v):
        try:
            return round(float(v))
        except (TypeError, ValueError):
            return v

    if not isinstance(seg, dict):
        return ("", 0, 0, 0)
    typ = _segment_type_norm(seg)
    return (typ, _r(seg.get("pos", 0)), _r(seg.get("extent_lo", 0)), _r(seg.get("extent_hi", 0)))


def _blank_seg(t: str, pos: int, lo: int, hi: int, sh: int) -> Dict[str, Any]:
    return {
        "type": t,
        "pos": int(pos),
        "extent_lo": int(lo),
        "extent_hi": int(hi),
        "row_iy": 0,
        "row_y_lo": 0,
        "row_y_hi": int(sh),
    }


def dedupe_cut_segments(segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    out: List[Dict[str, Any]] = []
    for s in segments:
        k = _segment_key_normalized(s)
        if k in seen:
            continue
        seen.add(k)
        out.append(s)
    return out


def cut_segment_key(seg: Dict[str, Any]) -> Tuple:
    return _segment_key_normalized(seg)


def merge_reverse_flags(base: List[Dict[str, Any]], saved: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rev = {}
    for s in saved:
        k = cut_segment_key(s)
        if k[0] in ("H", "V"):
            rev[k] = bool(s.get("reverse"))
    out: List[Dict[str, Any]] = []
    for s in base:
        sc = dict(s)
        k = cut_segment_key(sc)
        if k in rev:
            sc["reverse"] = rev[k]
        out.append(sc)
    return out


def _merge_1d_intervals(intervals: List[Tuple[float, float]], gap: float) -> List[Tuple[float, float]]:
    if not intervals:
        return []
    iv = sorted((min(a, b), max(a, b)) for a, b in intervals)
    out: List[List[float]] = [[iv[0][0], iv[0][1]]]
    for a, b in iv[1:]:
        if a <= out[-1][1] + gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(x[0], x[1]) for x in out if x[1] - x[0] > 0.5]


def merge_collinear_cut_segments(
    segments: List[Dict[str, Any]], sw: int, sh: int
) -> List[Dict[str, Any]]:
    """H с одним pos и V с одним pos → один непрерывный проход (без дробления по колонкам)."""
    hs: Dict[int, List[Dict[str, Any]]] = {}
    vs: Dict[int, List[Dict[str, Any]]] = {}
    out: List[Dict[str, Any]] = []
    for s in segments or []:
        if not isinstance(s, dict):
            continue
        t = _segment_type_norm(s)
        if t == "H":
            k = int(round(float(s.get("pos", 0))))
            hs.setdefault(k, []).append(s)
        elif t == "V":
            k = int(round(float(s.get("pos", 0))))
            vs.setdefault(k, []).append(s)
        else:
            out.append(dict(s))

    for pos, group in hs.items():
        intervals = []
        for s in group:
            lo = float(s.get("extent_lo", 0))
            hi = float(s.get("extent_hi", sw))
            if hi < lo:
                lo, hi = hi, lo
            intervals.append((lo, hi))
        for lo, hi in _merge_1d_intervals(intervals, _MERGE_GAP_MM):
            out.append(_blank_seg("H", pos, int(round(lo)), int(round(hi)), sh))

    for pos, group in vs.items():
        intervals = []
        for s in group:
            lo = float(s.get("extent_lo", 0))
            hi = float(s.get("extent_hi", sh))
            if hi < lo:
                lo, hi = hi, lo
            intervals.append((lo, hi))
        for lo, hi in _merge_1d_intervals(intervals, _MERGE_GAP_MM):
            out.append(_blank_seg("V", pos, int(round(lo)), int(round(hi)), sh))

    return dedupe_cut_segments(out)


def _normalize_rects(raw) -> List[Dict[str, float]]:
    if isinstance(raw, dict):
        raw = list(raw.values())
    out: List[Dict[str, float]] = []
    for r in raw or []:
        if not isinstance(r, dict):
            continue
        try:
            out.append(
                {
                    "x": float(r.get("x", 0)),
                    "y": float(r.get("y", 0)),
                    "w": float(r.get("w", 0)),
                    "h": float(r.get("h", 0)),
                }
            )
        except (TypeError, ValueError):
            continue
    return [r for r in out if r["w"] > 0 and r["h"] > 0]


def _normalize_pieces(raw) -> List[Dict[str, float]]:
    return _normalize_rects(raw)


def supplement_waste_boundary_cuts(
    segments: List[Dict[str, Any]],
    pieces: List[Dict[str, Any]],
    waste_rects,
    sw: int,
    sh: int,
    eps: float = 1.5,
) -> List[Dict[str, Any]]:
    """
    Добавить резы по границе «деталь ↔ отход» (низ и право).
    Край листа (x≈0, x≈sw, y≈0, y≈sh) не трогаем — там лист уже обрезан.
    """
    pieces = _normalize_pieces(pieces)
    waste = _normalize_rects(waste_rects)
    segs = [dict(s) for s in (segments or []) if isinstance(s, dict)]
    keys = {_segment_key_normalized(s) for s in segs}

    def _add(seg: Dict[str, Any]) -> None:
        k = _segment_key_normalized(seg)
        if k in keys:
            return
        keys.add(k)
        segs.append(seg)

    swf, shf = float(sw), float(sh)

    for w in waste:
        wx, wy, ww, wh = w["x"], w["y"], w["w"], w["h"]
        wr, wb = wx + ww, wy + wh

        # Отход снизу от деталей → горизонтальный рез по верхней границе отхода
        above = [
            p
            for p in pieces
            if abs((p["y"] + p["h"]) - wy) <= eps and p["x"] < wr - eps and (p["x"] + p["w"]) > wx + eps
        ]
        if above:
            x0 = min(p["x"] for p in above)
            x1 = max(p["x"] + p["w"] for p in above)
            # Граница с отходом — не уже самого отхода; у нижней полосы листа — на всю ширину.
            x0 = min(x0, wx)
            x1 = max(x1, wr)
            y_cut = int(round(wy))
            if eps < y_cut < shf - eps:
                if wb >= shf - eps or ww >= swf - 2 * eps:
                    x0, x1 = 0.0, swf
                _add(_blank_seg("H", y_cut, int(round(x0)), int(round(x1)), sh))

        # Отход справа от деталей → вертикальный рез по левой границе отхода
        left = [
            p
            for p in pieces
            if abs((p["x"] + p["w"]) - wx) <= eps and p["y"] < wb - eps and (p["y"] + p["h"]) > wy + eps
        ]
        if left:
            y0 = min(p["y"] for p in left)
            y1 = max(p["y"] + p["h"] for p in left)
            y0 = min(y0, wy)
            y1 = max(y1, wb)
            x_cut = int(round(wx))
            if eps < x_cut < swf - eps:
                if wr >= swf - eps or wh >= shf - 2 * eps:
                    y0, y1 = 0.0, shf
                _add(_blank_seg("V", x_cut, int(round(y0)), int(round(y1)), sh))

    return segs


def _hv_count(segments: List[Dict[str, Any]]) -> int:
    return sum(1 for s in segments if _segment_type_norm(s) in ("H", "V"))


def finalize_cut_segments_for_g_export(
    segments: List[Dict[str, Any]],
    sw: int,
    sh: int,
    pieces: List[Dict[str, Any]] | None = None,
    waste_rects=None,
) -> List[Dict[str, Any]]:
    """Непрерывные проходы + границы с отходом для экспорта на Optima."""
    pieces = list(pieces or [])
    d = dedupe_cut_segments([dict(s) for s in (segments or []) if isinstance(s, dict)])
    d = supplement_waste_boundary_cuts(d, pieces, waste_rects, sw, sh)
    d = merge_collinear_cut_segments(d, sw, sh)
    for s in d:
        if _segment_type_norm(s) not in ("H", "V"):
            continue
        try:
            s["pos"] = int(round(float(s.get("pos", 0))))
        except (TypeError, ValueError):
            pass
    return dedupe_cut_segments(d)


def resolve_cut_segments_for_g_export(layout: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Полный набор сегментов для .G; направления reverse — из сохранённой схемы."""
    saved = [dict(s) for s in (layout.get("cut_segments") or []) if isinstance(s, dict)]
    sw = int(round(float(layout.get("sheet_width") or 0)))
    sh = int(round(float(layout.get("sheet_height") or 0)))
    pieces = list(layout.get("pieces") or layout.get("piece_list") or [])
    if isinstance(pieces, dict):
        pieces = list(pieces.values())
    waste_rects = layout.get("waste_rects") or []

    generated: List[Dict[str, Any]] = []
    lay_copy = deepcopy(layout)
    try:
        from logic.cutting_algorithm import assign_chocolate_bar_cut_segments_to_layout

        assign_chocolate_bar_cut_segments_to_layout(lay_copy)
        generated = [
            dict(s) for s in (lay_copy.get("cut_segments") or []) if isinstance(s, dict)
        ]
    except Exception:
        pass

    # База — дерево гильотины; если в сохранённой схеме больше осмысленных резов — берём её
    if _hv_count(saved) > _hv_count(generated) and saved:
        base = saved
    else:
        base = generated or saved

    if not base or sw <= 0 or sh <= 0:
        return merge_reverse_flags(base, saved)

    finalized = finalize_cut_segments_for_g_export(base, sw, sh, pieces, waste_rects)
    return merge_reverse_flags(finalized, saved)
