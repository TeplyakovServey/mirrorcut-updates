# -*- coding: utf-8 -*-
"""Парсер розничной цены с сайта МДМ (https://www.mdm-complect.ru/catalog/...)."""
from __future__ import annotations

import json
import os
import random
import re
import time
from typing import Any, Optional
from urllib.parse import urlparse

_MDM_HOME = "https://www.mdm-complect.ru/"
_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    "Accept-Encoding": "gzip, deflate, br",
    "DNT": "1",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}


def _env_float(name: str, default: float) -> float:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _is_mdm_url(url: str) -> bool:
    parsed = urlparse((url or "").strip())
    host = (parsed.hostname or "").lower()
    return "mdm-complect.ru" in host


def _category_url(product_url: str) -> str:
    path = urlparse(product_url).path.strip("/")
    parts = [p for p in path.split("/") if p]
    if len(parts) >= 2 and parts[0] == "catalog":
        return "%scatalog/%s/" % (_MDM_HOME, parts[1])
    return "%scatalog/" % _MDM_HOME


def _is_verification_page(html: str) -> bool:
    text = html or ""
    if "price-main" in text or 'itemprop="price"' in text:
        return False
    if "tmgrdfrend.fp.js" in text:
        return True
    low = text.lower()
    if "верификация" in low:
        return True
    if "не робот" in low:
        return True
    if "smartcaptcha" in low:
        return True
    return False


_IMPERSONATE_CANDIDATES = (
    "chrome124",
    "chrome120",
    "chrome110",
    "chrome101",
    "chrome99",
    "edge99",
    "safari15_5",
)


def _pick_curl_impersonate(curl_requests) -> str | None:
    preferred = (os.environ.get("MC_MDM_IMPERSONATE") or "").strip()
    candidates: list[str] = []
    if preferred:
        candidates.append(preferred)
    for name in _IMPERSONATE_CANDIDATES:
        if name not in candidates:
            candidates.append(name)
    for name in candidates:
        try:
            resp = curl_requests.get(_MDM_HOME, impersonate=name, timeout=12)
            if resp.status_code == 200:
                return name
        except Exception as exc:
            msg = str(exc).lower()
            if "not supported" in msg or "impersonat" in msg:
                continue
            continue
    return None


def _make_requests_session(timeout: int = 20):
    import requests

    session = requests.Session()
    session.headers.update(_BROWSER_HEADERS)

    def _get(url: str, *, referer: str = "") -> str:
        headers = {"Referer": referer} if referer else {}
        resp = session.get(url, timeout=timeout, headers=headers)
        resp.raise_for_status()
        return resp.text or ""

    session._mdm_get = _get  # type: ignore[attr-defined]
    return session


def _make_curl_session(curl_requests, impersonate: str, timeout: int = 20):
    session = curl_requests.Session()

    def _get(url: str, *, referer: str = "") -> str:
        headers = {}
        if referer:
            headers["Referer"] = referer
        resp = session.get(
            url,
            timeout=timeout,
            impersonate=impersonate,
            headers=headers,
        )
        resp.raise_for_status()
        return resp.text or ""

    session._mdm_get = _get  # type: ignore[attr-defined]
    return session


def _parse_price_token(raw: str) -> Optional[float]:
    token = (raw or "").strip().split()[0]
    token = token.replace("\xa0", "").replace(" ", "").replace(",", ".")
    token = re.sub(r"[^\d.]", "", token)
    if not token:
        return None
    try:
        return float(token)
    except ValueError:
        return None


def _price_from_json_ld(soup) -> Optional[float]:
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or script.get_text() or "")
        except Exception:
            continue
        nodes: list[Any]
        if isinstance(data, list):
            nodes = data
        elif isinstance(data, dict):
            nodes = [data]
        else:
            continue
        for node in nodes:
            if not isinstance(node, dict):
                continue
            offers = node.get("offers")
            if isinstance(offers, list):
                offer_list = offers
            elif isinstance(offers, dict):
                offer_list = [offers]
            else:
                offer_list = []
            for offer in offer_list:
                if not isinstance(offer, dict):
                    continue
                price = offer.get("price") or offer.get("lowPrice") or offer.get("highPrice")
                if price is not None:
                    try:
                        return float(str(price).replace(",", "."))
                    except ValueError:
                        continue
    return None


def _price_from_soup(soup) -> Optional[float]:
    price_block = soup.find("div", class_="price-main")
    if price_block:
        val = _parse_price_token(price_block.get_text(" ", strip=True))
        if val is not None:
            return val

    for tag in soup.select('[itemprop="price"]'):
        content = tag.get("content")
        if content:
            val = _parse_price_token(str(content))
            if val is not None:
                return val
        val = _parse_price_token(tag.get_text(" ", strip=True))
        if val is not None:
            return val

    val = _price_from_json_ld(soup)
    if val is not None:
        return val
    return None


def _price_from_html(html: str) -> Optional[float]:
    if _is_verification_page(html):
        return None
    try:
        from bs4 import BeautifulSoup  # type: ignore[import-not-found]

        soup = BeautifulSoup(html, "lxml")
        val = _price_from_soup(soup)
        if val is not None:
            return val
    except Exception:
        pass

    match = re.search(r"(\d+[.,]\d+)\s*(?:руб|₽|RUB)", html or "", re.IGNORECASE)
    if match:
        return _parse_price_token(match.group(1))
    return None


def _backend_mode() -> str:
    mode = (os.environ.get("MC_MDM_BACKEND") or "auto").strip().lower()
    if mode in ("auto", "http", "playwright", "browser"):
        return mode
    return "auto"


class MdmPriceFetcher:
    """Один прогон — одна сессия. На ПК по умолчанию Playwright (капча МДМ)."""

    def __init__(
        self,
        *,
        timeout: int = 20,
        retries: int | None = None,
        batch_size: int | None = None,
        batch_pause_sec: float | None = None,
        browser_session=None,
    ) -> None:
        self.timeout = timeout
        self.retries = retries if retries is not None else _env_int("MC_MDM_RETRIES", 4)
        self.batch_size = batch_size if batch_size is not None else _env_int("MC_MDM_BATCH_SIZE", 12)
        self.batch_pause_sec = (
            batch_pause_sec
            if batch_pause_sec is not None
            else _env_float("MC_MDM_BATCH_PAUSE_SEC", 45.0)
        )
        self._session = None
        self._backend = "none"
        self._requests_since_warmup = 0
        self._last_category = _MDM_HOME + "catalog/petli/"
        self._cookies_file = (os.environ.get("MC_MDM_COOKIES_FILE") or "").strip()
        self._browser_session = browser_session
        self._own_browser_session = None
        self._backend_mode = _backend_mode()

    def _make_session(self):
        try:
            from curl_cffi import requests as curl_requests  # type: ignore[import-not-found]

            impersonate = _pick_curl_impersonate(curl_requests)
            if impersonate:
                self._backend = "curl_cffi:%s" % impersonate
                return _make_curl_session(curl_requests, impersonate, self.timeout)
        except ImportError:
            pass
        except Exception:
            pass

        self._backend = "requests"
        return _make_requests_session(self.timeout)

    def _load_cookies(self, session) -> None:
        if not self._cookies_file or not os.path.isfile(self._cookies_file):
            return
        try:
            import http.cookiejar

            jar = http.cookiejar.MozillaCookieJar(self._cookies_file)
            jar.load(ignore_discard=True, ignore_expires=True)
            if hasattr(session, "cookies"):
                session.cookies.update(jar)
        except Exception:
            pass

    def _reset_session(self) -> None:
        self._session = self._make_session()
        self._load_cookies(self._session)
        self._requests_since_warmup = 0

    def _sleep(self, sec: float) -> None:
        if sec > 0:
            time.sleep(sec)

    def _warmup(self, category_url: str) -> None:
        if self._session is None:
            self._reset_session()
        get = self._session._mdm_get  # type: ignore[attr-defined]
        try:
            get(_MDM_HOME)
            self._sleep(random.uniform(1.0, 2.0))
            get(category_url, referer=_MDM_HOME)
            self._sleep(random.uniform(0.8, 1.6))
        except Exception as exc:
            msg = str(exc).lower()
            if "not supported" in msg or "impersonat" in msg:
                self._backend = "requests"
                self._session = _make_requests_session(self.timeout)
                get = self._session._mdm_get  # type: ignore[attr-defined]
                get(_MDM_HOME)
                self._sleep(random.uniform(1.0, 2.0))
                get(category_url, referer=_MDM_HOME)
                self._sleep(random.uniform(0.8, 1.6))
            else:
                raise
        self._requests_since_warmup = 0

    def _maybe_batch_pause(self) -> None:
        if self.batch_size <= 0:
            return
        if self._requests_since_warmup > 0 and self._requests_since_warmup % self.batch_size == 0:
            pause = self.batch_pause_sec + random.uniform(0, 8)
            self._sleep(pause)
            self._warmup(self._last_category)

    def _playwright_ready(self) -> bool:
        try:
            from FASAD.mdm_browser import playwright_available

            return playwright_available()
        except Exception:
            return False

    def _get_browser_session(self):
        if self._browser_session is not None:
            return self._browser_session
        if self._own_browser_session is None:
            from FASAD.mdm_browser import MdmBrowserSession

            self._own_browser_session = MdmBrowserSession()
            self._own_browser_session.__enter__()
            self._backend = "playwright"
        return self._own_browser_session

    def close(self) -> None:
        if self._own_browser_session is not None:
            try:
                self._own_browser_session.__exit__(None, None, None)
            except Exception:
                pass
            self._own_browser_session = None

    def _fetch_via_browser(self, url: str) -> Optional[float]:
        session = self._get_browser_session()
        for attempt in range(max(1, self.retries)):
            val = session.fetch_price(url, timeout_sec=self.timeout)
            if val is not None:
                return val
            time.sleep(2.0 * (attempt + 1))
        return None

    def _fetch_via_http(self, url: str) -> Optional[float]:
        category_url = _category_url(url)
        self._last_category = category_url
        if self._session is None:
            self._warmup(category_url)

        captcha_waits = (18.0, 40.0, 75.0)
        for attempt in range(max(1, self.retries)):
            self._maybe_batch_pause()
            if self._session is None:
                self._warmup(category_url)

            try:
                get = self._session._mdm_get  # type: ignore[attr-defined]
                html = get(url, referer=category_url)
            except Exception:
                self._reset_session()
                self._warmup(category_url)
                continue

            self._requests_since_warmup += 1

            if _is_verification_page(html):
                wait = captcha_waits[min(attempt, len(captcha_waits) - 1)]
                self._sleep(wait)
                self._reset_session()
                self._warmup(category_url)
                continue

            val = _price_from_html(html)
            if val is not None:
                return val

            self._sleep(1.5 * (attempt + 1))

        return None

    def fetch(self, url: str) -> Optional[float]:
        url = (url or "").strip()
        if not url.startswith("http") or not _is_mdm_url(url):
            return None

        if self._browser_session is not None:
            return self._fetch_via_browser(url)

        mode = self._backend_mode
        use_browser = mode in ("playwright", "browser") or (
            mode == "auto" and self._playwright_ready()
        )
        if use_browser:
            val = self._fetch_via_browser(url)
            if val is not None or mode in ("playwright", "browser"):
                return val
            if mode == "auto":
                self._backend = "http(fallback)"
                return self._fetch_via_http(url)
            return None

        self._backend = "http"
        return self._fetch_via_http(url)


_default_fetcher: MdmPriceFetcher | None = None


def get_fetcher() -> MdmPriceFetcher:
    global _default_fetcher
    if _default_fetcher is None:
        _default_fetcher = MdmPriceFetcher()
    return _default_fetcher


def reset_fetcher() -> None:
    global _default_fetcher
    if _default_fetcher is not None:
        _default_fetcher.close()
    _default_fetcher = None


def fetch_price_from_mdm_url(url: str, timeout: int = 20, *, retries: int = 4) -> Optional[float]:
    """
    Загрузить страницу по URL и извлечь розничную цену для физических лиц (руб.).

    Работает только для домена mdm-complect.ru. Возвращает float или None.
    """
    fetcher = MdmPriceFetcher(timeout=timeout, retries=retries)
    try:
        return fetcher.fetch(url)
    finally:
        fetcher.close()
