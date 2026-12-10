# -*- coding: utf-8 -*-
"""Playwright-браузер для обхода Yandex SmartCaptcha на mdm-complect.ru."""
from __future__ import annotations

import os
import random
import time
from pathlib import Path
from typing import Optional

_MDM_HOME = "https://www.mdm-complect.ru/"


def _env_bool(name: str, default: bool) -> bool:
    raw = (os.environ.get(name) or "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def browser_state_path() -> Path:
    override = (os.environ.get("MC_MDM_BROWSER_STATE") or "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parent / ".mdm_browser_state.json"


def playwright_available() -> bool:
    try:
        import playwright  # noqa: F401

        return True
    except ImportError:
        return False


def browser_state_exists() -> bool:
    path = browser_state_path()
    return path.is_file() and path.stat().st_size > 32


class MdmBrowserSession:
    """Один браузер на весь прогон синхронизации цен."""

    def __init__(self, *, headless: bool | None = None) -> None:
        if headless is None:
            headless = _env_bool("MC_MDM_HEADLESS", True)
        self._headless = headless
        self._state_path = browser_state_path()
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None
        self._warmed = False

    def __enter__(self) -> "MdmBrowserSession":
        from playwright.sync_api import sync_playwright

        self._playwright = sync_playwright().start()
        self._browser = self._playwright.chromium.launch(headless=self._headless)
        ctx_kwargs: dict = {
            "locale": "ru-RU",
            "viewport": {"width": 1280, "height": 900},
            "user_agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
        }
        if self._state_path.is_file():
            ctx_kwargs["storage_state"] = str(self._state_path)
        self._context = self._browser.new_context(**ctx_kwargs)
        self._page = self._context.new_page()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            if self._context is not None:
                self._state_path.parent.mkdir(parents=True, exist_ok=True)
                self._context.storage_state(path=str(self._state_path))
        except Exception:
            pass
        for obj in (self._page, self._context, self._browser):
            try:
                if obj is not None:
                    obj.close()
            except Exception:
                pass
        try:
            if self._playwright is not None:
                self._playwright.stop()
        except Exception:
            pass
        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None

    def _warmup(self, category_url: str, timeout_ms: int) -> None:
        if self._warmed or self._page is None:
            return
        self._page.goto(_MDM_HOME, wait_until="domcontentloaded", timeout=timeout_ms)
        time.sleep(random.uniform(0.8, 1.4))
        self._page.goto(category_url, wait_until="domcontentloaded", timeout=timeout_ms)
        time.sleep(random.uniform(0.5, 1.0))
        self._warmed = True

    def fetch_price(self, url: str, *, timeout_sec: int = 25) -> Optional[float]:
        from FASAD.mdm_parser import (
            _category_url,
            _is_verification_page,
            _price_from_html,
        )

        url = (url or "").strip()
        if not url.startswith("http"):
            return None
        if self._page is None:
            return None

        timeout_ms = max(5000, int(timeout_sec * 1000))
        category_url = _category_url(url)
        self._warmup(category_url, timeout_ms)

        try:
            self._page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        except Exception:
            return None

        try:
            self._page.wait_for_selector(
                'div.price-main, [itemprop="price"], .smart-captcha, iframe',
                timeout=8000,
            )
        except Exception:
            pass

        time.sleep(random.uniform(0.4, 0.9))
        html = self._page.content()
        if _is_verification_page(html):
            return None
        return _price_from_html(html)


def run_interactive_captcha_setup(parent=None) -> bool:
    """
    Открыть видимый Chromium, дать пользователю пройти капчу, сохранить cookies.
    Вызывать с главного потока Qt (не из QThread).
    """
    if not playwright_available():
        if parent is not None:
            from PyQt5.QtWidgets import QMessageBox

            QMessageBox.warning(
                parent,
                "МДМ — капча",
                "Установите Playwright:\n\n"
                "  pip install playwright\n"
                "  playwright install chromium",
            )
        return False

    from PyQt5.QtWidgets import QMessageBox

    state_path = browser_state_path()
    session = MdmBrowserSession(headless=False)
    try:
        session.__enter__()
        page = session._page
        assert page is not None
        page.goto(_MDM_HOME, wait_until="domcontentloaded", timeout=60000)
        QMessageBox.information(
            parent,
            "МДМ — капча",
            "В открывшемся окне Chromium:\n\n"
            "1. Пройдите проверку «Я не робот», если появится.\n"
            "2. Откройте любую карточку товара с ценой.\n"
            "3. Нажмите OK в этом окне — сессия сохранится для программы.",
        )
        session.__exit__(None, None, None)
    except Exception as exc:
        try:
            session.__exit__(None, None, None)
        except Exception:
            pass
        QMessageBox.critical(parent, "МДМ — капча", "Ошибка браузера:\n%s" % exc)
        return False

    if browser_state_exists():
        QMessageBox.information(
            parent,
            "МДМ — капча",
            "Сессия сохранена:\n%s\n\nМожно запускать обновление цен." % state_path,
        )
        return True

    QMessageBox.warning(
        parent,
        "МДМ — капча",
        "Не удалось сохранить сессию браузера.\nПовторите прохождение капчи.",
    )
    return False
