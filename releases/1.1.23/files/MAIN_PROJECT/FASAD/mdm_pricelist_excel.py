# -*- coding: utf-8 -*-
"""Разбор Excel-прайса МДМ и сопоставление с facades_*."""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from db_main import (
    facades_get_all_angle_seal,
    facades_get_all_corners,
    facades_get_all_hinges,
    facades_get_all_plates,
    facades_get_all_profiles,
    facades_get_all_screws,
    facades_get_all_seal,
    facades_update_mdm_excel_match,
)
from FASAD.mdm_price_sync import (
    KIND_LABELS,
    MdmPriceTask,
    collect_mdm_price_tasks,
)

_ARTICLE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-/]{2,}$")


@dataclass
class MdmExcelRow:
    article: str
    name: str
    price: float
    row_no: int


@dataclass
class MdmExcelMatch:
    task: MdmPriceTask
    new_price: Optional[int]
    old_price: Optional[int]
    change: str  # up | down | same | fail | skip
    matched_article: str = ""
    matched_name: str = ""
    score: float = 0.0
    message: str = ""


@dataclass
class MdmExcelSyncStats:
    total: int = 0
    done: int = 0
    updated: int = 0
    unchanged: int = 0
    failed: int = 0
    skipped: int = 0
    errors: List[str] = None  # type: ignore[assignment]
    matches: List[MdmExcelMatch] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.errors is None:
            self.errors = []
        if self.matches is None:
            self.matches = []


def _price_int(value) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(math.ceil(float(value)))
    except (TypeError, ValueError):
        return None


def _norm_text(value: str) -> str:
    text = (value or "").lower().replace("ё", "е")
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _tokens(value: str) -> set[str]:
    return {w for w in _norm_text(value).split() if len(w) > 1}


def _catalog_id_from_link(link: str) -> str:
    m = re.search(r"/catalog/[^/]+/(\d+)/?", link or "")
    return m.group(1) if m else ""


def _is_article(value: str) -> bool:
    value = (value or "").strip()
    if not value or value.isdigit():
        return False
    return bool(_ARTICLE_RE.match(value))


def parse_mdm_pricelist_excel(file_path: str) -> Tuple[List[MdmExcelRow], Optional[str]]:
    if not os.path.isfile(file_path):
        return [], "Файл не найден: %s" % file_path
    try:
        import openpyxl
    except ImportError:
        return [], "Установите openpyxl: pip install openpyxl"

    try:
        wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
    except Exception as exc:
        return [], "Не удалось открыть Excel: %s" % exc

    rows: List[MdmExcelRow] = []
    try:
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            for row_no, row in enumerate(ws.iter_rows(values_only=True), start=1):
                if not row:
                    continue
                article_raw = row[0]
                name_raw = row[1] if len(row) > 1 else ""
                price_raw = row[3] if len(row) > 3 else None
                article = str(article_raw or "").strip()
                if not article or article.lower() in ("артикул", "раздел"):
                    continue
                if not _is_article(article):
                    continue
                if not isinstance(price_raw, (int, float)):
                    continue
                price = float(price_raw)
                if price <= 0:
                    continue
                rows.append(
                    MdmExcelRow(
                        article=article.upper(),
                        name=str(name_raw or "").strip(),
                        price=price,
                        row_no=row_no,
                    )
                )
    finally:
        wb.close()

    if not rows:
        return [], "В Excel не найдено строк с артикулом и ценой"
    return rows, None


def _build_indexes(excel_rows: List[MdmExcelRow]) -> Tuple[Dict[str, MdmExcelRow], List[MdmExcelRow]]:
    by_article: Dict[str, MdmExcelRow] = {}
    for row in excel_rows:
        by_article.setdefault(row.article, row)
    return by_article, excel_rows


def _score_name(query: str, candidate: str) -> float:
    q = _tokens(query)
    c = _tokens(candidate)
    if not q or not c:
        return 0.0
    return len(q & c) / float(len(q | c))


def _color_kind(color: str) -> str:
    c = _norm_text(color)
    if not c:
        return ""
    if "черн" in c and "никел" in c:
        return "black_nickel"
    if "никел" in c:
        return "nickel"
    if "графит" in c:
        return "graphite"
    if "хром" in c:
        return "chrome"
    if "бел" in c:
        return "white"
    if "черн" in c:
        return "black"
    return c


def _excel_color_kinds(name: str, article: str) -> set[str]:
    kinds: set[str] = set()
    n = _norm_text(name)
    a = (article or "").upper()
    if "черн" in n and "никел" in n:
        kinds.add("black_nickel")
    elif "никел" in n:
        kinds.add("nickel")
    if "графит" in n:
        kinds.add("graphite")
    if "хром" in n:
        kinds.add("chrome")
    if "-BL" in a or a.endswith("BL"):
        kinds.add("black_nickel")
    elif "никел" in n:
        kinds.add("nickel")
    if "-CR" in a or "CR" in a.split("-")[-1][:2]:
        kinds.add("chrome")
    if not kinds and ("никел" in n or "-ND" in a):
        kinds.add("nickel")
    return kinds


def _color_match_score(task_color: str, excel_name: str, excel_article: str) -> float:
    want = _color_kind(task_color)
    if not want:
        return 0.5
    hints = _excel_color_kinds(excel_name, excel_article)
    if not hints:
        return 0.4
    if want in hints:
        return 1.0
    if want == "nickel" and "black_nickel" in hints:
        return 0.0
    if want == "black_nickel" and "nickel" in hints and "black_nickel" not in hints:
        return 0.0
    return 0.2


def _series_profile_kind(series: str) -> str:
    s = (series or "").upper()
    if "PRISMA" in s or "FUTURIS" in s or "TURIS" in s:
        return "aluminum"
    return "standard"


def _task_profile_kind(task: MdmPriceTask) -> str:
    text = " ".join(p for p in (task.name, task.label, task.series) if p)
    if _series_profile_kind(task.series) == "aluminum":
        return "aluminum"
    n = _norm_text(text)
    if "ал" in n and "проф" in n:
        return "aluminum"
    return "standard"


def _build_expected_mdm_article(task: MdmPriceTask) -> Optional[str]:
    """Собрать артикул МДМ HELIOS (HP90…) из серии, названия и цвета."""
    text = " ".join(p for p in (task.name, task.label, task.series) if p)
    mount = _mount_kind(text)
    mount_code = {"half_overlay": "HO", "inset": "INS", "overlay": "FO"}.get(mount)
    if not mount_code:
        return None

    mid = ""
    if _damper_kind(text) == "no_damper":
        mid = "-NDS" if _spring_kind(text) == "no_spring" else "-ND"

    al = "-AL" if _task_profile_kind(task) == "aluminum" else ""
    bl = "-BL" if _color_kind(task.color) == "black_nickel" else ""

    return "HP90%s%s%s%s" % (mount_code, mid, al, bl)


def _article_profile_kind(article: str, excel_name: str) -> str:
    a = (article or "").upper()
    n = _norm_text(excel_name)
    if "-AL-" in a or ("ал" in n and "проф" in n):
        return "aluminum"
    return "standard"


def _mount_kind(text: str) -> str:
    n = _norm_text(text)
    if "полунаклад" in n:
        return "half_overlay"
    if "вклад" in n:
        return "inset"
    if "наклад" in n:
        return "overlay"
    return ""


def _article_mount_kind(article: str) -> str:
    a = (article or "").upper()
    if "INS" in a:
        return "inset"
    if "HO" in a:
        return "half_overlay"
    if "FO" in a:
        return "overlay"
    return ""


def _spring_kind(text: str) -> str:
    n = _norm_text(text)
    if re.search(r"без\s+пружин", n):
        return "no_spring"
    return ""


def _damper_kind(text: str) -> str:
    n = _norm_text(text)
    if re.search(r"без\s+амортиз", n) or re.search(r"без\s+довод", n):
        return "no_damper"
    if "довод" in n or "амортиз" in n:
        return "with_damper"
    return ""


def _article_damper_kind(article: str, excel_name: str) -> str:
    a = (article or "").upper()
    n = _norm_text(excel_name)
    if "-NDS" in a or "-ND-" in a or re.search(r"без\s+амортиз", n) or re.search(r"без\s+довод", n):
        return "no_damper"
    if "довод" in n or "амортиз" in n:
        return "with_damper"
    return "with_damper"


def _article_spring_kind(article: str, excel_name: str) -> str:
    a = (article or "").upper()
    n = _norm_text(excel_name)
    if "-NDS" in a or re.search(r"без\s+пружин", n):
        return "no_spring"
    return "with_spring"


def _attribute_match_score(task: MdmPriceTask, row: MdmExcelRow) -> float:
    text = " ".join(
        p for p in (task.name, task.label, task.series) if p
    )
    want_mount = _mount_kind(text)
    got_mount = _article_mount_kind(row.article)
    if want_mount and got_mount and want_mount != got_mount:
        return 0.0

    want_profile = _task_profile_kind(task)
    got_profile = _article_profile_kind(row.article, row.name)
    if want_profile == "aluminum" and got_profile != "aluminum":
        return 0.0
    if want_profile == "standard" and got_profile == "aluminum":
        return 0.0

    want_spring = _spring_kind(text)
    got_spring = _article_spring_kind(row.article, row.name)
    if want_spring == "no_spring" and got_spring != "no_spring":
        return 0.0
    if want_spring != "no_spring" and got_spring == "no_spring":
        return 0.0

    want_damper = _damper_kind(text)
    got_damper = _article_damper_kind(row.article, row.name)
    if want_damper == "no_damper" and got_damper != "no_damper":
        return 0.0
    if want_damper == "with_damper" and got_damper == "no_damper":
        return 0.0

    score = 1.0
    if want_profile and got_profile and want_profile == got_profile:
        score = min(score + 0.15, 1.0)
    if want_mount and got_mount and want_mount == got_mount:
        score = min(score + 0.1, 1.0)
    if want_spring and got_spring and want_spring == got_spring:
        score = min(score + 0.1, 1.0)
    return score


def match_task_to_excel_row(
    task: MdmPriceTask,
    by_article: Dict[str, MdmExcelRow],
    excel_rows: List[MdmExcelRow],
    *,
    min_score: float = 0.45,
) -> Tuple[Optional[MdmExcelRow], float]:
    number = (task.number or "").strip().upper()
    if number and _is_article(number) and number in by_article:
        row = by_article[number]
        if _color_match_score(task.color, row.name, row.article) >= 0.5:
            return row, 1.0

    expected = _build_expected_mdm_article(task)
    if expected and expected in by_article:
        row = by_article[expected]
        if not task.color or _color_match_score(task.color, row.name, row.article) >= 0.5:
            return row, 1.0

    best_row: Optional[MdmExcelRow] = None
    best_score = 0.0
    query = task.label
    if task.color and task.color not in query:
        query = "%s %s" % (query, task.color)

    for row in excel_rows:
        name_score = _score_name(query, row.name)
        color_score = _color_match_score(task.color, row.name, row.article)
        attr_score = _attribute_match_score(task, row)
        if task.color and color_score <= 0.0:
            continue
        if attr_score <= 0.0:
            continue
        if name_score < min_score * 0.85:
            continue
        score = name_score * 0.55 + color_score * 0.25 + attr_score * 0.20
        if score > best_score:
            best_score = score
            best_row = row

    if best_row is not None and best_score >= min_score:
        return best_row, best_score

    catalog_id = _catalog_id_from_link(task.link)
    if catalog_id:
        for row in excel_rows:
            if catalog_id in row.article or catalog_id in row.name:
                if not task.color or _color_match_score(task.color, row.name, row.article) >= 0.5:
                    return row, 0.5

    return None, best_score


def _change_kind(old_price: Optional[int], new_price: Optional[int]) -> str:
    if new_price is None:
        return "fail"
    if old_price is None:
        return "up"
    if new_price > old_price:
        return "up"
    if new_price < old_price:
        return "down"
    return "same"


def _apply_update(task: MdmPriceTask, new_price: int, mdm_article: str, *, price_changed: bool) -> None:
    facades_update_mdm_excel_match(
        task.kind,
        task.row_id,
        new_price,
        mdm_article,
        price_changed=price_changed,
    )


def _format_log_line(match: MdmExcelMatch) -> str:
    kind_label = KIND_LABELS.get(match.task.kind, match.task.kind)
    old_s = match.old_price if match.old_price is not None else "—"
    art = (" [%s]" % match.matched_article) if match.matched_article else ""
    if match.change == "same":
        return "= %s id=%s %s \u20bd%s" % (kind_label, match.task.row_id, match.new_price, art)
    if match.change in ("up", "down"):
        diff = (match.new_price or 0) - (match.old_price or 0)
        sign = "+%s" % diff if diff > 0 else str(diff)
        return "OK %s id=%s %s -> %s \u20bd (%s)%s" % (
            kind_label,
            match.task.row_id,
            old_s,
            match.new_price,
            sign,
            art,
        )
    return "FAIL %s id=%s — %s" % (kind_label, match.task.row_id, match.message)


def run_mdm_price_sync_from_excel(
    tasks: List[MdmPriceTask],
    excel_path: str,
    *,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
    on_log: Optional[Callable[[str, str], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> MdmExcelSyncStats:
    from db_main import facades_fix_swapped_helios_hinge_links_if_needed

    try:
        swapped = facades_fix_swapped_helios_hinge_links_if_needed()
        if swapped and on_log:
            on_log(
                "Исправлены перепутанные ссылки каталога NIMBUS/PRISMA: %s пар"
                % swapped,
                "info",
            )
    except Exception as exc:
        if on_log:
            on_log("WARN не удалось проверить ссылки петель: %s" % exc, "info")

    stats = MdmExcelSyncStats(total=len(tasks))
    excel_rows, err = parse_mdm_pricelist_excel(excel_path)
    if err:
        stats.failed = len(tasks)
        stats.errors.append(err)
        if on_log:
            on_log("ERROR " + err, "fail")
        return stats

    by_article, all_rows = _build_indexes(excel_rows)
    if on_log:
        on_log(
            "Прайс МДМ: %s позиций в Excel, обновляем %s в базе"
            % (len(excel_rows), len(tasks)),
            "info",
        )

    for idx, task in enumerate(tasks):
        if should_cancel and should_cancel():
            break

        kind_label = KIND_LABELS.get(task.kind, task.kind)
        msg = "%s: %s" % (kind_label, task.label)
        if on_progress:
            on_progress(idx, stats.total, msg)

        row, score = match_task_to_excel_row(task, by_article, all_rows)
        if row is None:
            stats.failed += 1
            match = MdmExcelMatch(
                task=task,
                new_price=None,
                old_price=task.current_price,
                change="fail",
                score=score,
                message="нет совпадения в Excel (score=%.2f)" % score,
            )
            stats.matches.append(match)
            line = _format_log_line(match)
            stats.errors.append(line)
            if on_log:
                on_log(line, "fail")
            stats.done = idx + 1
            continue

        new_price = _price_int(row.price)
        if new_price is None:
            stats.failed += 1
            match = MdmExcelMatch(
                task=task,
                new_price=None,
                old_price=task.current_price,
                change="fail",
                matched_article=row.article,
                matched_name=row.name,
                message="некорректная цена в Excel",
            )
            stats.matches.append(match)
            line = _format_log_line(match)
            stats.errors.append(line)
            if on_log:
                on_log(line, "fail")
            stats.done = idx + 1
            continue

        change = _change_kind(task.current_price, new_price)
        match = MdmExcelMatch(
            task=task,
            new_price=new_price,
            old_price=task.current_price,
            change=change,
            matched_article=row.article,
            matched_name=row.name,
            score=score,
        )
        stats.matches.append(match)

        if change == "same":
            stats.unchanged += 1
        else:
            stats.updated += 1
        _apply_update(task, new_price, row.article, price_changed=(change != "same"))

        line = _format_log_line(match)
        if on_log:
            on_log(line, change if change in ("up", "down", "same") else "fail")

        stats.done = idx + 1
        if on_progress:
            on_progress(stats.done, stats.total, msg)

    return stats


def run_mdm_price_sync_auto(
    tasks: List[MdmPriceTask] | None = None,
    *,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
    on_log: Optional[Callable[[str, str], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> MdmExcelSyncStats:
    from FASAD.mdm_pricelist_link import discover_pricelist_xlsx_url, download_pricelist_xlsx

    if tasks is None:
        tasks = collect_mdm_price_tasks()

    stats = MdmExcelSyncStats(total=len(tasks))
    if not tasks:
        return stats

    try:
        if on_log:
            on_log("Поиск ссылки на Excel-прайс МДМ…", "info")
        url = discover_pricelist_xlsx_url()
        if on_log:
            on_log("Ссылка: %s" % url, "info")
        path = download_pricelist_xlsx()
        if on_log:
            on_log("Скачан: %s" % path, "info")
    except Exception as exc:
        stats.failed = len(tasks)
        msg = "Не удалось скачать прайс: %s" % exc
        stats.errors.append(msg)
        if on_log:
            on_log("ERROR " + msg, "fail")
        return stats

    return run_mdm_price_sync_from_excel(
        tasks,
        path,
        on_progress=on_progress,
        on_log=on_log,
        should_cancel=should_cancel,
    )
