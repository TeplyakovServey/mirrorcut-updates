# -*- coding: utf-8 -*-
"""Экспорт файлов .G для стола PRAKTIK / Optima (GALIL) из layout раскроя MIRROR_CUT."""
from __future__ import annotations

import copy
import io
import os
import re
import zipfile
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

_P400_SUFFIX_UNDERSCORES = 32
_G_WASTE_LABEL = "OTXOD"


def _safe_int(v, default: int = 0) -> int:
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return default


@dataclass
class GExportContext:
    """Сквозной контекст нумерации по заказу (несколько листов в одном ZIP)."""

    remnant_display_numbers: List[Any] = field(default_factory=list)
    remnant_index: int = 0
    export_order_id: int = 0
    piece_k_lookup: Dict[Any, int] = field(default_factory=dict)
    piece_counter: int = 1
    k_base: Optional[int] = None


def g_files_zip_filename(order_id: Any) -> str:
    """Имя ZIP-архива: номер заказа в БД (orders.id), например 17.zip."""
    try:
        return "%d.zip" % int(order_id)
    except (TypeError, ValueError):
        return "0.zip"


# Облекалка: отступ от нижнего края на всю ширину и от левого края на всю высоту.
_OBLEKALKA_BY_THICKNESS_MM = {4: 10, 5: 13, 6: 17, 8: 25, 10: 30}
# По кромке листа не режем: инструмент цепляет стекло и тащит его.
_SHEET_EDGE_CLEARANCE_MM = 2.0


def oblekalka_mm(thickness_mm: int) -> int:
    th = int(thickness_mm or 0)
    if th in _OBLEKALKA_BY_THICKNESS_MM:
        return _OBLEKALKA_BY_THICKNESS_MM[th]
    if th <= 0:
        return _OBLEKALKA_BY_THICKNESS_MM[4]
    nearest = min(_OBLEKALKA_BY_THICKNESS_MM, key=lambda known: abs(known - th))
    return _OBLEKALKA_BY_THICKNESS_MM[nearest]


def _resolve_thickness_mm(layout: Dict[str, Any]) -> int:
    th = _safe_int(layout.get("thickness_mm"), 0)
    if th > 0:
        return th
    for key in ("sheet_thickness_mm", "thickness"):
        th = _safe_int(layout.get(key), 0)
        if th > 0:
            return th
    for p in layout.get("pieces") or []:
        if not isinstance(p, dict):
            continue
        th = _safe_int(p.get("thickness_mm"), 0)
        if th > 0:
            return th
    return 4


def order_z_number(order_info: Dict[str, Any] | None) -> str:
    info = order_info or {}
    kn = info.get("k_number")
    if kn is not None and str(kn).strip() != "":
        try:
            return str(int(kn))
        except (TypeError, ValueError):
            pass
    oid = info.get("order_id") or info.get("id")
    try:
        return str(int(oid))
    except (TypeError, ValueError):
        return "0"


def _material_folder_name(material: str, thickness_mm: Any) -> str:
    mat = (material or "материал").strip() or "материал"
    th = _safe_int(thickness_mm, 0)
    th_s = str(th) if th > 0 else "?"
    safe = re.sub(r'[<>:"/\\|?*]', "_", mat).strip() or "материал"
    return "%s_%s" % (safe, th_s)


def g_file_basename(
    order_info: Dict[str, Any] | None,
    sheet_index: int,
    sheet_width: int,
    sheet_height: int,
    batch_seq: int = 1,
) -> str:
    z = order_z_number(order_info)
    return "Z%s_%d_%d_%d_%d.G" % (
        z,
        int(sheet_index),
        int(batch_seq),
        int(sheet_width),
        int(sheet_height),
    )


def _layout_y_to_p400_y(layout_y: int, height: int, sheet_height: int) -> int:
    """В P400 координата Y — от нижнего края листа (как на столе Optima)."""
    return int(sheet_height) - int(layout_y) - int(height)


def _small_piece_threshold_mm() -> int:
    try:
        from user_settings import get_small_piece_mm

        return int(get_small_piece_mm())
    except Exception:
        return 200


def _normalize_pieces(layout: Dict[str, Any]) -> List[Dict[str, Any]]:
    raw = layout.get("pieces") or layout.get("piece_list") or []
    if isinstance(raw, dict):
        raw = list(raw.values()) if raw else []
    return [p for p in raw if isinstance(p, dict)]


def _parse_k_display_number(raw: Any) -> Optional[int]:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    if s.upper().startswith("K"):
        s = s[1:].strip()
    try:
        return int(s)
    except (TypeError, ValueError):
        return None


def _format_customer_piece_p400_label(k_disp: int) -> str:
    """Только номер этикетки: __K25 (без имени получателя)."""
    return "__K%d" % int(k_disp)


def _assign_piece_p400_labels_for_layout(
    pieces: List[Dict[str, Any]], ctx: GExportContext, sheet_index: int = 0
) -> Dict[int, str]:
    """K-номера из карты этикеток (build_order_cut_piece_k_lookup) — как на сайте."""
    lookup = ctx.piece_k_lookup or {}
    labels: Dict[int, str] = {}
    for idx, p in enumerate(pieces):
        w = _safe_int(p.get("w"), 0)
        h = _safe_int(p.get("h"), 0)
        if w <= 0 or h <= 0:
            continue
        k_disp = None
        uid = str(p.get("piece_uid") or "").strip()
        if uid:
            k_disp = lookup.get(("uid", uid))
        if k_disp is None:
            k_disp = lookup.get(("sheet", int(sheet_index), idx))
        if k_disp is None:
            n = ctx.piece_counter
            ctx.piece_counter += 1
            try:
                from logic.labels import sticker_k_display_number

                k_disp = sticker_k_display_number(n, ctx.k_base)
            except Exception:
                k_disp = (int(ctx.k_base) + n - 1) if ctx.k_base is not None else n
        labels[idx] = _format_customer_piece_p400_label(int(k_disp))
    return labels


def _format_p400_tail(label: str = "", number: Optional[int] = None, *, piece_label: str = "") -> str:
    """
    Хвост P400 как в эталоне Optima:
    - изделие заказчика: __K25
    - деловой остаток: __13 (без K)
    - отход: _OTXOD_ + 32 подчёркивания
    """
    if piece_label:
        tail = piece_label
    elif label and number is None:
        tail = "_%s_" % label.strip()
    elif label:
        tail = "_%s_%d" % (label.strip(), max(1, _safe_int(number, 1)))
    else:
        tail = "__%d" % max(1, _safe_int(number, 1))
    return tail + ("_" * _P400_SUFFIX_UNDERSCORES)


def _sorted_piece_indices(pieces: List[Dict[str, Any]]) -> List[int]:
    """Порядок P400: сверху вниз, слева направо."""
    return sorted(
        range(len(pieces)),
        key=lambda i: (_safe_int(pieces[i].get("y"), 0), _safe_int(pieces[i].get("x"), 0)),
    )


def _zone_caption(piece_label: str = "", label: str = "", number: Optional[int] = None) -> str:
    if piece_label:
        text = str(piece_label).strip().strip("_")
        return text or "K"
    if label and number is None:
        return str(label).strip() or "OTXOD"
    if number is not None and not label:
        return str(int(number))
    if label:
        return ("%s %s" % (str(label).strip(), number)).strip()
    return "K"


def _fit_label_box(w: int, h: int, text: str) -> Tuple[int, int]:
    """Прямоугольник надписи внутри детали. Шрифт растёт с деталью и остаётся внутри неё."""
    w = max(1, int(w))
    h = max(1, int(h))
    caption = (text or "K").strip() or "K"
    chars = max(1, len(caption))
    short = min(w, h)
    font = int(round(short * 0.42))
    font = max(8, min(48, font, h, w))
    char_w = 0.68
    while font > 8:
        box_w = int(round(chars * font * char_w))
        if box_w <= w and font <= h:
            return max(8, min(w, box_w)), max(8, min(h, font))
        font -= 1
    return max(8, min(w, int(round(chars * 8 * char_w)))), max(8, min(h, 8))


def _format_p400_zone(
    x: int,
    layout_y: int,
    w: int,
    h: int,
    sheet_height: int,
    *,
    label: str = "",
    number: Optional[int] = None,
    piece_label: str = "",
) -> str:
    y_p400 = _layout_y_to_p400_y(layout_y, h, sheet_height)
    caption = _zone_caption(piece_label, label, number)
    lw, lh = _fit_label_box(w, h, caption)
    core = "%d_%d_%d_%d_%d_%d" % (x, y_p400, w, h, lw, lh)
    return core + _format_p400_tail(label, number, piece_label=piece_label)


def _build_p400_zones(
    layout: Dict[str, Any],
    ctx: GExportContext,
    sheet_index: int = 0,
) -> List[str]:
    """
    Все зоны листа для P4001…: изделия, деловые остатки, отходы (ОТХОД).
    Порядок: изделия → остатки → отходы (как в эталонных .G Optima).
    """
    sh = _safe_int(layout.get("sheet_height"), 0)
    if sh <= 0:
        return []

    pieces = _normalize_pieces(layout)
    zones: List[str] = []
    piece_labels = _assign_piece_p400_labels_for_layout(pieces, ctx, sheet_index)

    for idx in _sorted_piece_indices(pieces):
        p = pieces[idx]
        w = _safe_int(p.get("w"), 0)
        h = _safe_int(p.get("h"), 0)
        if w <= 0 or h <= 0:
            continue
        x = _safe_int(p.get("x"), 0)
        y = _safe_int(p.get("y"), 0)
        num = piece_labels.get(idx, "__K1")
        zones.append(_format_p400_zone(x, y, w, h, sh, piece_label=num))

    for i, r in enumerate(layout.get("business_rects") or []):
        if not isinstance(r, dict):
            continue
        w = _safe_int(r.get("w"), 0)
        h = _safe_int(r.get("h"), 0)
        if w <= 0 or h <= 0:
            continue
        x = _safe_int(r.get("x"), 0)
        y = _safe_int(r.get("y"), 0)
        gi = ctx.remnant_index + i
        sticker = None
        if gi < len(ctx.remnant_display_numbers) and ctx.remnant_display_numbers[gi]:
            sticker = ctx.remnant_display_numbers[gi]
        num = _safe_int(sticker, 0) if sticker is not None else 0
        if num <= 0:
            num = gi + 1
        zones.append(_format_p400_zone(x, y, w, h, sh, label="", number=num))

    ctx.remnant_index += len(layout.get("business_rects") or [])

    for r in layout.get("waste_rects") or []:
        if not isinstance(r, dict):
            continue
        w = _safe_int(r.get("w"), 0)
        h = _safe_int(r.get("h"), 0)
        if w <= 0 or h <= 0:
            continue
        x = _safe_int(r.get("x"), 0)
        y = _safe_int(r.get("y"), 0)
        zones.append(
            _format_p400_zone(
                x,
                y,
                w,
                h,
                sh,
                label=_G_WASTE_LABEL,
                number=None,
            )
        )

    return zones


def _resolve_cut_segments(layout: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Сегменты схемы раскроя без пересборки и без укорачивания."""
    try:
        from logic.cut_segments_export import resolve_cut_segments_for_g_export

        return list(resolve_cut_segments_for_g_export(layout) or [])
    except Exception:
        return [
            s
            for s in (layout.get("cut_segments") or [])
            if isinstance(s, dict) and str(s.get("type") or "").strip().upper() in ("H", "V")
        ]


def _ordered_segments(layout: Dict[str, Any]) -> List[Dict[str, Any]]:
    return _resolve_cut_segments(layout)


def _segment_to_cut_ops(seg: Dict[str, Any], sw: int, sh: int) -> Optional[Tuple[str, float, float, float]]:
    """Полная линия схемы. Y файла — от нижнего края листа."""
    t = str(seg.get("type") or "H").strip().upper()
    pos = float(seg.get("pos", 0))
    lo = float(seg.get("extent_lo", 0))
    hi = float(seg.get("extent_hi", sw if t == "H" else sh))
    if hi < lo:
        lo, hi = hi, lo
    if hi - lo <= 0.01:
        return None
    reverse = bool(seg.get("reverse"))
    if t == "H":
        gy = float(sh) - pos
        x0, x1 = lo, hi
        if reverse:
            x0, x1 = x1, x0
        return ("H", gy, x0, x1)
    if t != "V":
        return None
    gx = pos
    y0, y1 = float(sh) - hi, float(sh) - lo
    if reverse:
        y0, y1 = y1, y0
    return ("V", gx, y0, y1)


def _fmt_g_axis(v: float) -> str:
    if abs(v - round(v)) < 0.01:
        return "%.0f" % v
    return "%.1f" % v


def _fmt_g00(x: float, y: float, *, first: bool = False) -> str:
    if first:
        return "G00 X%s Y%s" % (_fmt_g_axis(x), _fmt_g_axis(y))
    fx = _fmt_g_axis(x)
    fy = _fmt_g_axis(y)
    if "." in fx and "." not in fy:
        return "G00 X%s Y%s" % (fx, fy)
    if "." not in fx and "." in fy:
        return "G00 X%s Y%s" % (fx, fy)
    if "." in fx:
        return "G00 X%s Y%s" % (fx, fy)
    return "G00 X%s Y%s" % (fx, fy)


def _fmt_g01(x: float, y: float) -> str:
    return "G01 X%s Y%s" % (_fmt_g_axis(x), _fmt_g_axis(y))


def _pull_inside_sheet(start: float, end: float, span: float) -> Optional[Tuple[float, float]]:
    """Концы реза, попавшие в 2 мм от кромки листа, сдвигаются внутрь. Середина реза остаётся."""
    lo = float(_SHEET_EDGE_CLEARANCE_MM)
    hi = float(span) - lo
    if hi - lo <= 0.01:
        return None

    def clamp(v: float) -> float:
        if v < lo:
            return lo
        if v > hi:
            return hi
        return v

    a, b = clamp(float(start)), clamp(float(end))
    if abs(b - a) <= 0.01:
        return None
    return a, b


def _cut_line_on_sheet(pos: float, span: float) -> bool:
    lo = float(_SHEET_EDGE_CLEARANCE_MM)
    hi = float(span) - lo
    return lo - 0.01 <= float(pos) <= hi + 0.01


def _p3010_font_hint(layout: Dict[str, Any]) -> str:
    """Верхняя высота надписи на листе. Мелкие зоны сами берут меньший прямоугольник."""
    heights: List[int] = []
    for p in _normalize_pieces(layout):
        w = _safe_int(p.get("w"), 0)
        h = _safe_int(p.get("h"), 0)
        if w > 0 and h > 0:
            heights.append(_fit_label_box(w, h, "K00")[1])
    for rect in list(layout.get("business_rects") or []) + list(layout.get("waste_rects") or []):
        if not isinstance(rect, dict):
            continue
        w = _safe_int(rect.get("w"), 0)
        h = _safe_int(rect.get("h"), 0)
        if w > 0 and h > 0:
            sample = "OTXOD" if rect in (layout.get("waste_rects") or []) else "000"
            heights.append(_fit_label_box(w, h, sample)[1])
    if not heights:
        return ""
    return str(max(heights))


def _gcode_lines_from_layout(layout: Dict[str, Any]) -> List[str]:
    sw = _safe_int(layout.get("sheet_width"), 0)
    sh = _safe_int(layout.get("sheet_height"), 0)
    if sw <= 0 or sh <= 0:
        return ["G17", "G92 X0 Y0", "G90", "M04", "M30"]
    ops: List[Tuple[str, float, float, float]] = []
    for seg in _ordered_segments(layout):
        op = _segment_to_cut_ops(seg, sw, sh)
        if op:
            ops.append(op)
    lines = ["G17", "G92 X0 Y0", "G90"]
    margin = oblekalka_mm(_resolve_thickness_mm(layout))
    if 0 < margin < sw and 0 < margin < sh:
        ops.insert(0, ("V", float(margin), 0.0, float(sh)))
        ops.insert(0, ("H", float(margin), 0.0, float(sw)))
    ops = [op for op in ops if op[0] == "H"] + [op for op in ops if op[0] != "H"]
    first_cut = True
    for t, pos, start, end in ops:
        if t == "H":
            if not _cut_line_on_sheet(pos, sh):
                continue
            span = _pull_inside_sheet(start, end, sw)
            if not span:
                continue
            gy, x0, x1 = pos, span[0], span[1]
            lines.append(_fmt_g00(x0, gy, first=first_cut))
            if first_cut:
                lines.append("M03")
                first_cut = False
            lines.append("M07")
            lines.append(_fmt_g01(x1, gy))
            lines.append("M08")
        else:
            if not _cut_line_on_sheet(pos, sw):
                continue
            span = _pull_inside_sheet(start, end, sh)
            if not span:
                continue
            gx, y0, y1 = pos, span[0], span[1]
            lines.append(_fmt_g00(gx, y0, first=first_cut))
            if first_cut:
                lines.append("M03")
                first_cut = False
            lines.append("M07")
            lines.append(_fmt_g01(gx, y1))
            lines.append("M08")
    lines.extend(["M04", "G90G00X10Y10Z0", "M23", "M24", "M30"])
    return lines


def _encode_g_content_cp1251(content: str) -> bytes:
    """Строго cp1251 — как эталонные .G Optima (не UTF-8)."""
    return content.encode("cp1251", errors="strict")


def make_g_export_context(order_info: Dict[str, Any] | None) -> GExportContext:
    ctx = GExportContext()
    info = dict(order_info or {})
    oid = info.get("order_id") or info.get("id")
    try:
        oid_int = int(oid)
    except (TypeError, ValueError):
        oid_int = 0
    ctx.export_order_id = oid_int

    kn = info.get("k_number")
    if kn is None and oid_int >= 1:
        try:
            from db import models as db_models

            row = db_models.get_order(oid_int)
            if row:
                kn = row.get("k_number") if isinstance(row, dict) else dict(row).get("k_number")
        except Exception:
            pass
    try:
        ctx.k_base = int(kn) if kn is not None else None
    except (TypeError, ValueError):
        ctx.k_base = None
    if oid_int < 1:
        return ctx
    try:
        from db import models as db_models

        ctx.remnant_display_numbers = list(db_models.get_remnant_display_numbers_by_order_id(oid_int) or [])
    except Exception:
        pass
    return ctx


def layout_to_g_content(
    layout: Dict[str, Any],
    order_info: Dict[str, Any] | None = None,
    *,
    sheet_index: int = 1,
    batch_seq: int = 1,
    g_ctx: GExportContext | None = None,
) -> str:
    sw = _safe_int(layout.get("sheet_width"), 0)
    sh = _safe_int(layout.get("sheet_height"), 0)
    th = _resolve_thickness_mm(layout)
    pieces = _normalize_pieces(layout)
    p400_zones = _build_p400_zones(layout, g_ctx or GExportContext(), sheet_index=max(0, int(sheet_index) - 1))
    p3009 = max(1, len(pieces)) if pieces else 1
    header = [
        "N01 P3000=%d" % sw,
        "N02 P3001=%d" % sh,
        "N03 P3002=0",
        "N04 P3003=0",
        "N05 P3004=0",
        "N06 P3005=0",
        "N07 P3006=1",
        "N08 P3007=%d*%d*%d" % (sh, sw, th),
        "N09 P3008=%d" % int(batch_seq),
        "N10 P3009=%d" % int(p3009),
        "N11 P3010=%s" % _p3010_font_hint(layout),
        "N12 P3011=%d" % th,
    ]
    for i, zone in enumerate(p400_zones, start=1):
        header.append("N%02d P4%03d=%s" % (12 + i, i, zone))
    body = _gcode_lines_from_layout(layout)
    return "\n".join(header + [""] + body) + "\n"


def iter_g_files_for_layouts(
    layouts: List[Dict[str, Any]],
    order_info: Dict[str, Any] | None = None,
) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    ctx = make_g_export_context(order_info)
    valid_layouts: List[Dict[str, Any]] = []
    for lay in layouts or []:
        if not isinstance(lay, dict):
            continue
        sw = _safe_int(lay.get("sheet_width"), 0)
        sh = _safe_int(lay.get("sheet_height"), 0)
        if sw <= 0 or sh <= 0:
            continue
        if not (_normalize_pieces(lay) or lay.get("cut_segments")):
            continue
        valid_layouts.append(lay)
    try:
        try:
            from logic.piece_k_lookup import build_order_cut_piece_k_lookup
        except ImportError:
            from logic.labels import build_order_cut_piece_k_lookup

        ctx.piece_k_lookup = build_order_cut_piece_k_lookup(ctx.export_order_id, valid_layouts)
    except Exception:
        ctx.piece_k_lookup = {}
    for idx, lay in enumerate(valid_layouts, start=1):
        sw = _safe_int(lay.get("sheet_width"), 0)
        sh = _safe_int(lay.get("sheet_height"), 0)
        folder = _material_folder_name(str(lay.get("material") or ""), _resolve_thickness_mm(lay))
        fname = g_file_basename(order_info, idx, sw, sh, batch_seq=1)
        rel = "%s/%s" % (folder, fname)
        out.append(
            (
                rel,
                layout_to_g_content(lay, order_info, sheet_index=idx, batch_seq=1, g_ctx=ctx),
            )
        )
    return out


def write_g_files_to_dir(
    layouts: List[Dict[str, Any]],
    order_info: Dict[str, Any] | None,
    output_dir: str,
) -> List[str]:
    written: List[str] = []
    root = os.path.abspath(output_dir)
    os.makedirs(root, exist_ok=True)
    for rel, content in iter_g_files_for_layouts(layouts, order_info):
        path = os.path.join(root, *rel.replace("\\", "/").split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(_encode_g_content_cp1251(content))
        written.append(path)
    return written


def build_g_files_zip_bytes(
    layouts: List[Dict[str, Any]],
    order_info: Dict[str, Any] | None = None,
) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, content in iter_g_files_for_layouts(layouts, order_info):
            zf.writestr(rel.replace("\\", "/"), _encode_g_content_cp1251(content))
    return buf.getvalue()


def write_g_files_zip(
    layouts: List[Dict[str, Any]],
    order_info: Dict[str, Any] | None,
    zip_path: str,
) -> str:
    data = build_g_files_zip_bytes(layouts, order_info)
    path = os.path.abspath(zip_path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


def order_info_from_row(order_row: Dict[str, Any] | None) -> Dict[str, Any]:
    row = dict(order_row or {})
    return {
        "order_id": row.get("id"),
        "id": row.get("id"),
        "k_number": row.get("k_number"),
        "client_name": row.get("client_name"),
    }
