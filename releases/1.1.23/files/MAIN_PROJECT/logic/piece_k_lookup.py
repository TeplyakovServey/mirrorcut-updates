# -*- coding: utf-8 -*-
"""K-номера деталей для P400 (общий лист — у каждого заказа свой k_number)."""
from __future__ import annotations

from typing import Any, Dict, Optional


def _sticker_k(piece_seq: int, k_base=None) -> int:
    try:
        kb = int(k_base) if k_base is not None else None
    except (TypeError, ValueError):
        kb = None
    seq = max(1, int(piece_seq))
    if kb is not None:
        return kb + seq - 1
    return seq


def build_order_cut_piece_k_lookup(order_id, layouts=None) -> Dict[Any, int]:
    """
    K по владельцу детали (piece_uid / source_order_id).
    Ключи: ('sheet', i, j), ('uid', piece_uid).
    """
    try:
        from db import models as db_models
    except Exception:
        return {}

    try:
        export_oid = int(order_id)
    except (TypeError, ValueError):
        return {}
    if export_oid < 1:
        return {}

    if layouts is None:
        layouts = db_models.get_cut_layouts_for_overview(export_oid) or []

    _, storage_oid = db_models.get_cut_results_effective_for_order(export_oid)
    try:
        storage_oid = int(storage_oid or export_oid)
    except (TypeError, ValueError):
        storage_oid = export_oid

    k_base_cache: Dict[int, Optional[int]] = {}
    seq_by_order: Dict[int, int] = {}
    lookup: Dict[Any, int] = {}

    def _k_base(owner_oid: int):
        if owner_oid <= 0:
            return None
        if owner_oid in k_base_cache:
            return k_base_cache[owner_oid]
        kn = None
        try:
            row = db_models.get_order(owner_oid) or {}
            kn = row.get("k_number") if isinstance(row, dict) else dict(row).get("k_number")
        except Exception:
            kn = None
        try:
            kb = int(kn) if kn is not None else None
        except (TypeError, ValueError):
            kb = None
        k_base_cache[owner_oid] = kb
        return kb

    def _piece_owner_order_id(p):
        try:
            so = p.get("source_order_id")
            if so is not None:
                return int(so)
        except (TypeError, ValueError):
            pass
        uid = str(p.get("piece_uid") or "").strip()
        if uid and ":" in uid:
            head = uid.split(":", 1)[0]
            if head.isdigit():
                return int(head)
        if db_models._piece_belongs_to_source_order(p, export_oid):
            return export_oid
        if storage_oid == export_oid:
            return export_oid
        return storage_oid

    for sheet_i, lay in enumerate(layouts or []):
        if not isinstance(lay, dict):
            continue
        pieces = lay.get("pieces") or lay.get("piece_list") or []
        if isinstance(pieces, dict):
            pieces = list(pieces.values())
        for pi, p in enumerate(pieces):
            if not isinstance(p, dict):
                continue
            try:
                w = int(p.get("w") or p.get("width_mm") or 0)
                h = int(p.get("h") or p.get("height_mm") or 0)
            except (TypeError, ValueError):
                w = h = 0
            if w <= 0 or h <= 0:
                continue
            owner = _piece_owner_order_id(p)
            seq_by_order[owner] = int(seq_by_order.get(owner, 0)) + 1
            k_disp = _sticker_k(seq_by_order[owner], _k_base(owner))
            lookup[("sheet", sheet_i, pi)] = int(k_disp)
            uid = str(p.get("piece_uid") or "").strip()
            if uid:
                lookup[("uid", uid)] = int(k_disp)
    return lookup
