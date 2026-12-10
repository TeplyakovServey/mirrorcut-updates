# -*- coding: utf-8 -*-
"""Обновление розничных цен МДМ во всех facades_* с ссылкой на mdm-complect.ru."""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional

from db_main import (
    facades_get_all_angle_seal,
    facades_get_all_corners,
    facades_get_all_hinges,
    facades_get_all_plates,
    facades_get_all_profiles,
    facades_get_all_screws,
    facades_get_all_seal,
    facades_update_angle_seal_price,
    facades_update_corner_price,
    facades_update_hinge_price,
    facades_update_plate_price,
    facades_update_profile_price,
    facades_update_screw_price,
    facades_update_seal_price,
)
from FASAD.mdm_parser import MdmPriceFetcher, reset_fetcher

KIND_LABELS = {
    "profiles": "Профили",
    "hinges": "Петли",
    "screws": "Винты",
    "plates": "Площадки",
    "seal": "Уплотнитель",
    "corners": "Уголки",
    "angle_seal": "Уголки/уплотнитель",
}


@dataclass
class MdmPriceTask:
    kind: str
    row_id: int
    link: str
    label: str
    current_price: Optional[int]
    price_field: str
    number: str = ""
    color: str = ""
    series: str = ""
    name: str = ""


@dataclass
class MdmSyncStats:
    total: int = 0
    done: int = 0
    updated: int = 0
    unchanged: int = 0
    failed: int = 0
    skipped: int = 0
    errors: List[str] = field(default_factory=list)


def _is_mdm_link(url: str) -> bool:
    u = (url or "").strip().lower()
    return u.startswith("http") and "mdm-complect.ru" in u


def _price_int(value) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(math.ceil(float(value)))
    except (TypeError, ValueError):
        return None


def _row_label(kind: str, row: dict) -> str:
    if kind == "profiles":
        return "%s / %s / %s" % (
            row.get("series") or "",
            row.get("name") or "",
            row.get("color") or "",
        )
    if kind == "angle_seal":
        return "%s — %s" % (row.get("item_type") or "", row.get("variant") or "")
    parts = [str(row.get("number") or "").strip(), str(row.get("name") or "").strip()]
    color = str(row.get("color") or "").strip()
    if color and kind in ("hinges", "plates", "profiles"):
        parts.append(color)
    return " ".join(p for p in parts if p)


def collect_mdm_price_tasks() -> List[MdmPriceTask]:
    """Все позиции facades_* с ссылкой на mdm-complect.ru."""
    specs = (
        ("profiles", facades_get_all_profiles, "link", "price_per_meter"),
        ("hinges", facades_get_all_hinges, "link", "price"),
        ("screws", facades_get_all_screws, "link", "price"),
        ("plates", facades_get_all_plates, "link", "price"),
        ("seal", facades_get_all_seal, "link", "price"),
        ("corners", facades_get_all_corners, "link", "price"),
        ("angle_seal", facades_get_all_angle_seal, "link", "price"),
    )
    tasks: List[MdmPriceTask] = []
    for kind, loader, link_field, price_field in specs:
        rows = loader() or []
        for row in rows:
            link = str(row.get(link_field) or "").strip()
            if not _is_mdm_link(link):
                continue
            tasks.append(
                MdmPriceTask(
                    kind=kind,
                    row_id=int(row["id"]),
                    link=link,
                    label=_row_label(kind, row),
                    current_price=_price_int(row.get(price_field)),
                    price_field=price_field,
                    number=str(row.get("number") or "").strip(),
                    color=str(row.get("color") or "").strip(),
                    series=str(row.get("series") or "").strip(),
                    name=str(row.get("name") or "").strip(),
                )
            )
    return tasks


def _apply_update(task: MdmPriceTask, new_price: int) -> None:
    if task.kind == "profiles":
        facades_update_profile_price(task.row_id, new_price)
    elif task.kind == "hinges":
        facades_update_hinge_price(task.row_id, new_price)
    elif task.kind == "screws":
        facades_update_screw_price(task.row_id, new_price)
    elif task.kind == "plates":
        facades_update_plate_price(task.row_id, new_price)
    elif task.kind == "seal":
        facades_update_seal_price(task.row_id, new_price)
    elif task.kind == "corners":
        facades_update_corner_price(task.row_id, new_price)
    elif task.kind == "angle_seal":
        facades_update_angle_seal_price(task.row_id, new_price)


def run_mdm_price_sync(
    tasks: List[MdmPriceTask],
    *,
    pause_sec: float = 2.5,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
    on_log: Optional[Callable[[str], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> MdmSyncStats:
    stats = MdmSyncStats(total=len(tasks))
    reset_fetcher()

    browser_session = None
    fetcher = MdmPriceFetcher(retries=3)
    try:
        from FASAD.mdm_browser import MdmBrowserSession, browser_state_exists, playwright_available

        if playwright_available():
            browser_session = MdmBrowserSession()
            browser_session.__enter__()
            fetcher = MdmPriceFetcher(retries=3, browser_session=browser_session)
            if on_log:
                if browser_state_exists():
                    on_log("Браузер Playwright (сессия после капчи)")
                else:
                    on_log(
                        "Браузер Playwright — если все FAIL, нажмите «Капча МДМ» и повторите"
                    )
        elif on_log:
            on_log("Playwright не установлен — только HTTP (часто блокируется капчей)")
    except Exception as exc:
        if on_log:
            on_log("Браузер недоступен: %s" % exc)

    try:
        for idx, task in enumerate(tasks):
            if should_cancel and should_cancel():
                break

            kind_label = KIND_LABELS.get(task.kind, task.kind)
            msg = "%s: %s" % (kind_label, task.label)
            if on_progress:
                on_progress(idx, stats.total, msg)

            fetched = fetcher.fetch(task.link)
            if fetched is None:
                stats.failed += 1
                err = "%s id=%s — нет цены (капча/сайт)" % (kind_label, task.row_id)
                stats.errors.append(err)
                if on_log:
                    on_log("FAIL " + err)
                stats.done = idx + 1
                if pause_sec > 0:
                    time.sleep(pause_sec * 0.5)
                continue

            new_price = _price_int(fetched)
            if new_price is None:
                stats.failed += 1
                err = "%s id=%s — некорректная цена" % (kind_label, task.row_id)
                stats.errors.append(err)
                if on_log:
                    on_log("FAIL " + err)
                stats.done = idx + 1
                continue

            if task.current_price is not None and task.current_price == new_price:
                stats.unchanged += 1
                if on_log:
                    on_log("= %s id=%s %s ₽" % (kind_label, task.row_id, new_price))
            else:
                _apply_update(task, new_price)
                stats.updated += 1
                if on_log:
                    on_log(
                        "OK %s id=%s %s → %s ₽"
                        % (
                            kind_label,
                            task.row_id,
                            task.current_price if task.current_price is not None else "—",
                            new_price,
                        )
                    )

            stats.done = idx + 1
            if on_progress:
                on_progress(stats.done, stats.total, msg)

            if pause_sec > 0 and idx + 1 < len(tasks):
                time.sleep(pause_sec)
    finally:
        fetcher.close()
        if browser_session is not None:
            try:
                browser_session.__exit__(None, None, None)
            except Exception:
                pass
        reset_fetcher()

    return stats
