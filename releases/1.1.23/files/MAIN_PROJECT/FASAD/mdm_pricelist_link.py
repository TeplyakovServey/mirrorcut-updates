# -*- coding: utf-8 -*-
"""Поиск и загрузка прайс-листа МДМ (Excel с CDN)."""
from __future__ import annotations

import os
import re
import tempfile
import urllib.request
from typing import Iterable, List, Optional
from urllib.parse import urljoin

_MDM_HOME = "https://www.mdm-complect.ru/"
_CDN_XLSX_FALLBACK = "https://cdn.mdm-complect.ru/CONTENT/prices/priceRoznic.xlsx"

# Страницы без капчи, где в футере есть ссылка «Для физ. лиц».
_DISCOVERY_PAGES: tuple[str, ...] = (
    "https://www.mdm-complect.ru/online/svet/",
    "https://www.mdm-complect.ru/online/jalousie/",
    "https://www.mdm-complect.ru/contacts/",
    _MDM_HOME + "catalog/petli/",
)

_XLSX_HREF_RE = re.compile(
    r"""href=["']([^"']+\.(?:xlsx|xls))["']""",
    re.IGNORECASE,
)
_CDN_XLSX_RE = re.compile(
    r"""https?://cdn\.mdm-complect\.ru/CONTENT/prices/[^\s"'<>]+\.xlsx""",
    re.IGNORECASE,
)


def _abs_url(base: str, href: str) -> str:
    href = (href or "").strip()
    if not href:
        return ""
    if href.startswith("http"):
        return href
    return urljoin(base, href)


def extract_pricelist_urls(html: str, *, base_url: str = _MDM_HOME) -> List[str]:
    """Из HTML извлечь ссылки на Excel-прайс (приоритет — CDN priceRoznic.xlsx)."""
    if not html:
        return []

    found: list[str] = []
    seen: set[str] = set()

    for match in _CDN_XLSX_RE.finditer(html):
        url = match.group(0).strip()
        if url not in seen:
            seen.add(url)
            found.append(url)

    for match in _XLSX_HREF_RE.finditer(html):
        url = _abs_url(base_url, match.group(1))
        low = url.lower()
        if not low.endswith((".xlsx", ".xls")):
            continue
        if "price" not in low and "pric" not in low and "prays" not in low:
            # На сайте много посторонних xlsx — берём только прайс CDN/CONTENT/prices
            if "/content/prices/" not in low:
                continue
        if url not in seen:
            seen.add(url)
            found.append(url)

    found.sort(key=_url_score, reverse=True)
    return found


def _url_score(url: str) -> int:
    low = url.lower()
    score = 0
    if "priceroznic" in low:
        score += 100
    if "/content/prices/" in low:
        score += 50
    if low.endswith(".xlsx"):
        score += 10
    return score


def _fetch_html_requests(url: str, timeout: int = 20) -> str:
    import requests

    resp = requests.get(
        url,
        timeout=timeout,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "ru-RU,ru;q=0.9",
        },
    )
    resp.raise_for_status()
    return resp.text or ""


def _fetch_html_playwright(url: str, timeout_ms: int = 30000) -> str:
    from playwright.sync_api import sync_playwright

    from FASAD.mdm_browser import browser_state_path

    state = browser_state_path()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        ctx_kwargs = {"locale": "ru-RU"}
        if state.is_file():
            ctx_kwargs["storage_state"] = str(state)
        ctx = browser.new_context(**ctx_kwargs)
        page = ctx.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        html = page.content()
        browser.close()
    return html


def discover_pricelist_xlsx_url(*, use_playwright: bool = False) -> str:
    """
    Найти актуальный URL Excel-прайса для физ. лиц.
    Сначала проверяет CDN напрямую, затем парсит страницы сайта.
    """
    if _url_exists(_CDN_XLSX_FALLBACK):
        return _CDN_XLSX_FALLBACK

    fetch = _fetch_html_playwright if use_playwright else _fetch_html_requests
    for page_url in _DISCOVERY_PAGES:
        try:
            html = fetch(page_url)
        except Exception:
            continue
        if "робот" in (html or "").lower() or "smartcaptcha" in (html or "").lower():
            continue
        urls = extract_pricelist_urls(html, base_url=page_url)
        for url in urls:
            if _url_exists(url):
                return url

    if use_playwright:
        raise RuntimeError(
            "Не удалось найти ссылку на Excel-прайс МДМ. Загрузите файл вручную."
        )
    return discover_pricelist_xlsx_url(use_playwright=True)


def _url_exists(url: str, timeout: int = 15) -> bool:
    try:
        req = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 400
    except Exception:
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "Mozilla/5.0"},
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return 200 <= resp.status < 400
        except Exception:
            return False


def download_pricelist_xlsx(
    dest_path: str | None = None,
    *,
    url: str | None = None,
) -> str:
    """Скачать прайс-лист. Возвращает путь к локальному файлу."""
    xlsx_url = (url or "").strip() or discover_pricelist_xlsx_url()
    if not dest_path:
        dest_path = os.path.join(
            tempfile.gettempdir(),
            "mdm_priceRoznic_%s.xlsx" % os.getpid(),
        )
    urllib.request.urlretrieve(xlsx_url, dest_path)
    if not os.path.isfile(dest_path) or os.path.getsize(dest_path) < 1024:
        raise RuntimeError("Скачанный прайс МДМ пуст или повреждён")
    return dest_path
