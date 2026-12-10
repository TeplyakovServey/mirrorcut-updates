# -*- coding: utf-8 -*-
"""Общие правила ценообразования фасада: петли МДМ и сборка."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

PROFILE_WIDTH_HINTS: Dict[str, str] = {
    "F1-09": "узкий",
    "F1-12": "широкий",
    "F1-13": "широкий",
    "F1-14": "узкий",
    "F1-17": "узкий",
    "F1-19": "широкий",
    "F1-30": "широкий",
    "F1-31": "узкий",
    "F1-33": "широкий",
    "F1-37": "узкий",
}


def normalize_pricing_tier(value: Any) -> str:
    tier = str(value or "b2b").strip().lower()
    return tier if tier else "b2b"


def hinge_markup_factor(pricing_tier: Any) -> float:
    """B2B: +60% к рознице МДМ; физ. лицо и прочие: +100%."""
    return 1.60 if normalize_pricing_tier(pricing_tier) == "b2b" else 2.0


def hinge_markup_percent(pricing_tier: Any) -> int:
    return 60 if normalize_pricing_tier(pricing_tier) == "b2b" else 100


def hinge_client_unit_price(retail_price: Any, pricing_tier: Any) -> int:
    retail = float(retail_price or 0)
    if retail <= 0:
        return 0
    return int(round(retail * hinge_markup_factor(pricing_tier)))


def _profile_code(text: str) -> str:
    match = re.search(r"F1-\d{2}", str(text or ""), flags=re.IGNORECASE)
    return match.group(0).upper() if match else str(text or "").strip().upper()


def profile_width_class(profile: Any, hints: Optional[Dict[str, str]] = None) -> str:
    hints = hints or PROFILE_WIDTH_HINTS
    code = _profile_code(str(profile or ""))
    width = str(hints.get(code) or "").strip().lower()
    if width == "широкий":
        return "широкий"
    return "узкий"


def assembly_cost_per_item(
    profile: Any,
    height_mm: Any,
    width_mm: Any,
    *,
    hints: Optional[Dict[str, str]] = None,
) -> int:
    """Стоимость сборки одного изделия по профилю и максимальной стороне."""
    try:
        h = int(height_mm or 0)
        w = int(width_mm or 0)
    except (TypeError, ValueError):
        h, w = 0, 0
    max_side = max(h, w)
    is_wide = profile_width_class(profile, hints) == "широкий"
    if is_wide:
        return 600 if max_side < 1300 else 1200
    return 500 if max_side < 1300 else 1000


def assembly_cost_for_facade_payload(
    payload: Dict[str, Any],
    height_mm: Any,
    width_mm: Any,
    *,
    hints: Optional[Dict[str, str]] = None,
) -> int:
    """Сборка: если хотя бы одна сторона на широком профиле — тариф широкого."""
    hints = hints or PROFILE_WIDTH_HINTS
    profiles = payload.get("Профили_по_сторонам") or {}
    is_wide = False
    fallback_profile = payload.get("Профиль") or payload.get("profile") or ""
    for prof in profiles.values():
        if not isinstance(prof, dict):
            continue
        for field in ("series", "name"):
            code = str(prof.get(field) or "")
            if code and profile_width_class(code, hints) == "широкий":
                is_wide = True
                break
        if is_wide:
            break
    profile_for_rule = "широкий" if is_wide else profile_width_class(fallback_profile, hints)
    fake_profile = "F1-12" if profile_for_rule == "широкий" else "F1-09"
    return assembly_cost_per_item(fake_profile, height_mm, width_mm, hints=hints)


def assembly_note(profile: Any, height_mm: Any, width_mm: Any, *, hints: Optional[Dict[str, str]] = None) -> str:
    try:
        h = int(height_mm or 0)
        w = int(width_mm or 0)
    except (TypeError, ValueError):
        h, w = 0, 0
    width_class = profile_width_class(profile, hints)
    return "%s профиль; max %d×%d мм" % (width_class, h, w)


def facade_series_is_aluminum_profile(series: Any) -> bool:
    s = str(series or "").upper()
    return "PRISMA" in s or "FUTURIS" in s or "TURIS" in s


def facade_hinge_display_name(hinge: Any) -> str:
    """Название петли для UI: у PRISMA/FUTURIS добавляем пометку ал. профиля."""
    name = str((hinge or {}).get("name") or "").strip()
    if not name:
        return ""
    n = name.lower().replace("ё", "е")
    if facade_series_is_aluminum_profile((hinge or {}).get("series")):
        if "ал" not in n or "проф" not in n:
            return "%s (ал. профиль)" % name
    return name
