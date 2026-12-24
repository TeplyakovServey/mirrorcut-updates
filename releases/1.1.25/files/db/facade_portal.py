# -*- coding: utf-8 -*-
"""Просчёты сайта фасадов и логины клиентов в общей PostgreSQL."""
from __future__ import annotations

import json
import re
import secrets
import uuid
from typing import Any, Dict, List, Tuple

from db.connection import get_connection

STATUS_SUBMITTED = "оформлен"

_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS facade_portal_users (
  id SERIAL PRIMARY KEY,
  company_name TEXT NOT NULL DEFAULT '',
  inn TEXT NOT NULL DEFAULT '',
  organization_name TEXT NOT NULL DEFAULT '',
  login TEXT NOT NULL UNIQUE,
  password TEXT NOT NULL,
  email TEXT NOT NULL DEFAULT '',
  pricing_tier TEXT NOT NULL DEFAULT 'b2b',
  client_id INTEGER,
  blocked INTEGER NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE facade_portal_users ADD COLUMN IF NOT EXISTS blocked INTEGER NOT NULL DEFAULT 0;
CREATE UNIQUE INDEX IF NOT EXISTS facade_portal_users_inn_uidx
  ON facade_portal_users (inn) WHERE inn <> '';
CREATE TABLE IF NOT EXISTS facade_portal_estimates (
  id SERIAL PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES facade_portal_users(id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  updated_at TIMESTAMPTZ,
  order_date TEXT,
  order_no TEXT,
  comment TEXT,
  pricing_total INTEGER,
  items_count INTEGER NOT NULL DEFAULT 0,
  payload_json TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'просчет',
  is_draft INTEGER NOT NULL DEFAULT 0,
  transferred_order_id INTEGER
);
CREATE TABLE IF NOT EXISTS facade_portal_seen (
  id INTEGER PRIMARY KEY,
  last_seen_id INTEGER NOT NULL DEFAULT 0
);
INSERT INTO facade_portal_seen (id, last_seen_id)
VALUES (1, 0)
ON CONFLICT (id) DO NOTHING;
"""


def ensure_schema() -> None:
    statements = [part.strip() for part in _SCHEMA.split(";") if part.strip()]
    with get_connection() as conn:
        with conn.cursor() as cur:
            for statement in statements:
                cur.execute(statement)


def _iso(value: Any) -> Any:
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def unseen_count() -> int:
    ensure_schema()
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(*) AS n
                FROM facade_portal_estimates e
                CROSS JOIN facade_portal_seen s
                WHERE s.id = 1
                  AND e.id > s.last_seen_id
                  AND e.is_draft = 0
                """,
            )
            row = cur.fetchone() or {}
    return int(row.get("n") or 0)


def mark_seen() -> None:
    ensure_schema()
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE facade_portal_seen
                SET last_seen_id = COALESCE((
                    SELECT MAX(id) FROM facade_portal_estimates
                    WHERE is_draft = 0
                ), last_seen_id)
                WHERE id = 1
                """
            )


def list_submitted(limit: int = 300) -> List[Dict[str, Any]]:
    ensure_schema()
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT e.id, e.created_at, e.order_date, e.order_no, e.comment,
                       e.pricing_total, e.items_count, e.status, e.transferred_order_id,
                       u.login AS user_login, u.organization_name, u.inn, u.email,
                       u.client_id
                FROM facade_portal_estimates e
                JOIN facade_portal_users u ON u.id = e.user_id
                WHERE e.is_draft = 0
                ORDER BY e.created_at DESC, e.id DESC
                LIMIT %s
                """,
                (int(limit),),
            )
            rows = cur.fetchall() or []
    out = []
    for row in rows:
        item = dict(row)
        item["created_at"] = _iso(item.get("created_at"))
        out.append(item)
    return out


def get_detail(estimate_id: int) -> Dict[str, Any] | None:
    ensure_schema()
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT e.*, u.login AS user_login, u.organization_name, u.inn, u.email,
                       u.client_id, u.company_name
                FROM facade_portal_estimates e
                JOIN facade_portal_users u ON u.id = e.user_id
                WHERE e.id = %s
                """,
                (int(estimate_id),),
            )
            row = cur.fetchone()
    if not row:
        return None
    data = dict(row)
    data["created_at"] = _iso(data.get("created_at"))
    data["updated_at"] = _iso(data.get("updated_at"))
    try:
        data["order"] = json.loads(data.get("payload_json") or "{}")
    except json.JSONDecodeError:
        data["order"] = {}
    return data


def _slug(text: str) -> str:
    chars = []
    for ch in (text or "").strip().lower().replace("ё", "е"):
        if ch in _TRANSLIT:
            chars.append(_TRANSLIT[ch])
        elif ch.isascii() and ch.isalnum():
            chars.append(ch)
    slug = "".join(chars)
    return slug[:40] or "client"


def _unique_login(cur, base: str) -> str:
    login = base
    n = 2
    while True:
        cur.execute("SELECT 1 FROM facade_portal_users WHERE login = %s", (login,))
        if not cur.fetchone():
            return login
        login = "%s%d" % (base, n)
        n += 1


def _password() -> str:
    alphabet = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(8))


def provision_client_login(client: Dict[str, Any]) -> Dict[str, str]:
    """Создать логин сайта фасадов и записать его и на карточку, и в таблицу входа сайта."""
    ensure_schema()
    client_id = int(client["id"])
    card_login = (client.get("facad_login") or "").strip()
    card_password = str(client.get("facad_password") or "").strip()
    kind = (client.get("client_type") or "").strip()
    if kind == "individual":
        source = client.get("last_name") or client.get("name") or ""
    else:
        source = client.get("name") or ""
    org = (client.get("name") or "").strip()
    inn = (client.get("inn") or "").strip()
    email = (client.get("email") or "").strip()
    tier = (client.get("pricing_tier") or "b2b").strip() or "b2b"
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, login, password, blocked FROM facade_portal_users WHERE client_id = %s",
                (client_id,),
            )
            found = cur.fetchone()
            if not found and inn:
                cur.execute(
                    """
                    SELECT id, login, password, client_id, blocked
                    FROM facade_portal_users WHERE inn = %s
                    """,
                    (inn,),
                )
                by_inn = cur.fetchone()
                if by_inn:
                    if by_inn.get("client_id") and int(by_inn["client_id"]) != client_id:
                        raise ValueError("Этот ИНН уже привязан к другому логину сайта фасадов")
                    cur.execute(
                        "UPDATE facade_portal_users SET client_id = %s WHERE id = %s",
                        (client_id, by_inn["id"]),
                    )
                    found = by_inn
            if card_login and card_password:
                login, password = card_login, card_password
            elif found:
                login, password = found["login"], found["password"]
            else:
                login = _unique_login(cur, _slug(source))
                password = _password()
            blocked = int((found or {}).get("blocked") or 0)
            if found:
                cur.execute(
                    """
                    UPDATE facade_portal_users
                    SET company_name = %s,
                        organization_name = %s,
                        login = %s,
                        password = %s,
                        email = %s,
                        pricing_tier = %s,
                        client_id = %s
                    WHERE id = %s
                    """,
                    (org, org, login, password, email, tier, client_id, found["id"]),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO facade_portal_users
                      (company_name, inn, organization_name, login, password, email,
                       pricing_tier, client_id)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (org, inn, org, login, password, email, tier, client_id),
                )
            cur.execute(
                """
                UPDATE mirror_clients
                SET facad_login = %s, facad_password = %s, facad_blocked = %s
                WHERE id = %s
                """,
                (login, password, blocked, client_id),
            )
    return {"login": login, "password": password, "blocked": blocked}


def update_client_portal_credentials(client_id: int, login: str, password: str) -> Dict[str, str]:
    """Записать новый логин и пароль сайта фасадов на карточку и в таблицу входа."""
    ensure_schema()
    cid = int(client_id)
    login = (login or "").strip()
    password = str(password or "").strip()
    if not login or not password:
        raise ValueError("Укажите логин и пароль")
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id FROM facade_portal_users
                WHERE login = %s AND (client_id IS NULL OR client_id <> %s)
                """,
                (login, cid),
            )
            if cur.fetchone():
                raise ValueError("Такой логин уже занят")
            cur.execute(
                "SELECT id FROM facade_portal_users WHERE client_id = %s",
                (cid,),
            )
            found = cur.fetchone()
            if not found:
                raise ValueError("Сначала создайте логин и пароль")
            cur.execute(
                "UPDATE facade_portal_users SET login = %s, password = %s WHERE id = %s",
                (login, password, found["id"]),
            )
            cur.execute(
                "UPDATE mirror_clients SET facad_login = %s, facad_password = %s WHERE id = %s",
                (login, password, cid),
            )
    return {"login": login, "password": password}


def set_portal_blocked(client_id: int, blocked: bool) -> None:
    """Закрыть или открыть вход на сайт фасадов."""
    ensure_schema()
    flag = 1 if blocked else 0
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT facad_login FROM mirror_clients WHERE id = %s",
                (int(client_id),),
            )
            row = cur.fetchone() or {}
            login = (row.get("facad_login") or "").strip()
            cur.execute(
                """
                UPDATE facade_portal_users
                SET blocked = %s
                WHERE client_id = %s OR (%s <> '' AND login = %s)
                """,
                (flag, int(client_id), login, login),
            )
            cur.execute(
                "UPDATE mirror_clients SET facad_blocked = %s WHERE id = %s",
                (flag, int(client_id)),
            )


_PROFILE_CODE_RE = re.compile(r"F1-\d+", re.IGNORECASE)
# Тот же зазор, что на сайте просчёта: стекло = фасад минус это значение по ширине и по высоте.
_PROFILE_GLASS_INSET_MM = {
    "F1-09": 30,
    "F1-12": 17,
    "F1-13": 92,
    "F1-14": 35,
    "F1-17": 30,
    "F1-19": 29,
    "F1-30": 2,
    "F1-31": 5,
    "F1-33": 5,
    "F1-37": 4,
}
_PROFILE_ROWS: List[Dict[str, Any]] | None = None


def _portal_int(value, default: int = 0) -> int:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return default


def _profile_code_from_item(item: Dict[str, Any]) -> str:
    for key in ("profile", "profile_label", "profile_custom_text"):
        match = _PROFILE_CODE_RE.search(str(item.get(key) or ""))
        if match:
            return match.group(0).upper()
    return ""


def _desktop_profiles() -> List[Dict[str, Any]]:
    global _PROFILE_ROWS
    if _PROFILE_ROWS is not None:
        return _PROFILE_ROWS
    try:
        from db_main import facades_get_all_profiles

        rows = facades_get_all_profiles() or []
    except Exception:
        rows = []
    _PROFILE_ROWS = [r for r in rows if isinstance(r, dict)]
    return _PROFILE_ROWS


def _profile_for_portal_item(item: Dict[str, Any]) -> Dict[str, Any]:
    """Профиль программы по коду F1-xx из позиции сайта. Цвет — ближайший из каталога."""
    code = _profile_code_from_item(item)
    color = str(item.get("profile_color") or item.get("profile_custom_color") or "").strip()
    label = str(item.get("profile_label") or item.get("profile") or code or "Профиль").strip()
    best = None
    best_score = -1
    if code:
        token = re.compile(r"(?<![0-9])" + re.escape(code) + r"(?![0-9])", re.IGNORECASE)
        want = color.lower()
        for row in _desktop_profiles():
            name = str(row.get("name") or "")
            if not token.search(name):
                continue
            have = str(row.get("color") or "").strip().lower()
            score = 1
            if want and have == want:
                score = 3
            elif want and (want in have or have in want):
                score = 2
            if score > best_score:
                best = row
                best_score = score
    if best:
        return {
            "id": best.get("id"),
            "series": best.get("series") or "",
            "name": best.get("name") or label,
            "color": best.get("color") or color,
            "price_per_meter": float(best.get("price_per_meter") or 0),
        }
    return {
        "id": None,
        "series": "",
        "name": label,
        "color": color,
        "price_per_meter": 0.0,
    }


def _glass_opening_mm(item: Dict[str, Any]) -> Tuple[int, int] | tuple:
    """Размер стекла с сайта: готовые glass_* либо фасад минус зазор профиля."""
    gw = item.get("glass_width_mm")
    gh = item.get("glass_height_mm")
    try:
        if gw not in (None, "") and gh not in (None, ""):
            giw, gih = int(gw), int(gh)
            if giw > 0 and gih > 0:
                return giw, gih
    except (TypeError, ValueError):
        pass
    inset = _PROFILE_GLASS_INSET_MM.get(_profile_code_from_item(item))
    width = _portal_int(item.get("width_mm"))
    height = _portal_int(item.get("height_mm"))
    if inset and width > inset and height > inset:
        return width - int(inset), height - int(inset)
    return ()


def _glass_for_portal_item(item: Dict[str, Any]) -> Dict[str, Any]:
    thickness = item.get("material_thickness_mm")
    try:
        thickness_mm = int(thickness) if thickness not in (None, "") else 4
    except (TypeError, ValueError):
        thickness_mm = 4
    if thickness_mm <= 0:
        thickness_mm = 4
    glass = {
        "Название": str(item.get("material_type") or "Стекло"),
        "Цвет": str(item.get("material_variant") or ""),
        "Толщина (мм)": thickness_mm,
    }
    opening = _glass_opening_mm(item)
    if len(opening) == 2:
        glass["Ширина (мм)"] = opening[0]
        glass["Высота (мм)"] = opening[1]
    return glass


def portal_item_to_facade_payload(item: Dict[str, Any], meta: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """Одна позиция сайта в том виде, в каком менеджер сохраняет фасад. Суммы сайта не пересчитываются."""
    meta = meta or {}
    item = item if isinstance(item, dict) else {}
    profile = _profile_for_portal_item(item)
    sides = {side: dict(profile) for side in ("top", "bottom", "left", "right")}
    total = _portal_int(item.get("pricing_total"))
    breakdown = item.get("pricing_breakdown") if isinstance(item.get("pricing_breakdown"), dict) else {}
    return {
        "Тип": "Фасад",
        "source": "facade_portal",
        "portal_estimate_id": meta.get("portal_estimate_id"),
        "Ширина_мм": _portal_int(item.get("width_mm")),
        "Высота_мм": _portal_int(item.get("height_mm")),
        "Количество": max(1, _portal_int(item.get("qty"), 1)),
        "Профили_по_сторонам": sides,
        "Стекло": _glass_for_portal_item(item),
        "Уплотнитель": {"Цвет": "прозрачный"},
        "Винты": {"Цвет": "серебро"},
        "items": [item],
        "pricing_breakdown": breakdown,
        "pricing_total": total,
        "_total_rub": total,
        "organization": meta.get("organization") or "",
        "inn": meta.get("inn") or "",
        "login": meta.get("login") or "",
        "email": meta.get("email") or "",
        "order_no": meta.get("order_no") or "",
        "comment": meta.get("comment") or "",
    }


def _new_facade_product(payload: Dict[str, Any], *, product_id: str | None = None, template: Dict[str, Any] | None = None) -> Dict[str, Any]:
    base = dict(template or {})
    base["id"] = product_id or str(uuid.uuid4())
    base["kind"] = "facade"
    base.setdefault("status", "draft")
    base["payload"] = payload
    base.setdefault("payment_type", "unpaid")
    base.setdefault("surcharge_amount", 0)
    base.setdefault("surcharge_paid", False)
    base.setdefault("surcharge_payment_type", "unpaid")
    base.setdefault("cut_scheme_status", "none")
    base.setdefault("production_glass_status", "none")
    return base


def _portal_payload_needs_split(payload: Dict[str, Any]) -> bool:
    if str(payload.get("source") or "") != "facade_portal" and not payload.get("items"):
        return False
    items = [it for it in (payload.get("items") or []) if isinstance(it, dict)]
    if len(items) != 1:
        return bool(items) or str(payload.get("source") or "") == "facade_portal"
    profiles = payload.get("Профили_по_сторонам")
    has_size = payload.get("Ширина_мм") not in (None, "") and payload.get("Высота_мм") not in (None, "")
    glass = payload.get("Стекло") if isinstance(payload.get("Стекло"), dict) else {}
    opening = _glass_opening_mm(items[0])
    has_glass = (
        not opening
        or (
            glass.get("Ширина (мм)") not in (None, "")
            and glass.get("Высота (мм)") not in (None, "")
        )
    )
    return not (isinstance(profiles, dict) and profiles and has_size and has_glass)


def expand_portal_facade_products(products: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], bool]:
    """Старый заказ с несколькими позициями в одном изделии раскладывается на отдельные фасады."""
    changed = False
    out: List[Dict[str, Any]] = []
    for product in products or []:
        if not isinstance(product, dict) or str(product.get("kind") or "") != "facade":
            out.append(product)
            continue
        payload = product.get("payload") if isinstance(product.get("payload"), dict) else {}
        if not _portal_payload_needs_split(payload):
            out.append(product)
            continue
        items = [it for it in (payload.get("items") or []) if isinstance(it, dict)]
        if not items:
            out.append(product)
            continue
        changed = True
        meta = {
            "portal_estimate_id": payload.get("portal_estimate_id"),
            "organization": payload.get("organization") or "",
            "inn": payload.get("inn") or "",
            "login": payload.get("login") or "",
            "email": payload.get("email") or "",
            "order_no": payload.get("order_no") or "",
            "comment": payload.get("comment") or "",
        }
        for index, item in enumerate(items):
            piece = portal_item_to_facade_payload(item, meta)
            kept_id = str(product.get("id") or "") if index == 0 and product.get("id") else None
            out.append(_new_facade_product(piece, product_id=kept_id, template=product if index == 0 else None))
    return out, changed


def expand_portal_facade_bundle(raw: str | None) -> Tuple[str, bool]:
    text = raw if isinstance(raw, str) else ""
    try:
        data = json.loads(text) if text.strip() else None
    except json.JSONDecodeError:
        return text, False
    if not isinstance(data, dict) or not isinstance(data.get("products"), list):
        return text, False
    products, changed = expand_portal_facade_products(data["products"])
    if not changed:
        return text, False
    data["products"] = products
    try:
        ver = int(data.get("schema_version") or 2)
    except (TypeError, ValueError):
        ver = 2
    data["schema_version"] = max(ver, 2)
    return json.dumps(data, ensure_ascii=False), True


def transfer_to_order(estimate_id: int, *, created_by: Dict[str, Any] | None = None) -> int:
    """Создать заказ главной программы из отправленного просчёта. Повторно не создаёт."""
    detail = get_detail(estimate_id)
    if not detail:
        raise ValueError("Просчёт не найден")
    if int(detail.get("is_draft") or 0):
        raise ValueError("Черновик нельзя перенести в работу")
    already = detail.get("transferred_order_id")
    if already:
        return int(already)
    from db import models as db_models

    client_id = detail.get("client_id")
    inn = (detail.get("inn") or "").strip()
    client_name = (detail.get("organization_name") or detail.get("company_name") or "").strip()
    matched_id = None
    with get_connection() as conn:
        with conn.cursor() as cur:
            if client_id:
                cur.execute("SELECT id, name FROM mirror_clients WHERE id = %s", (int(client_id),))
                row = cur.fetchone()
                if row:
                    matched_id = row["id"]
                    client_name = row.get("name") or client_name
            if matched_id is None and inn:
                cur.execute(
                    "SELECT id, name FROM mirror_clients WHERE inn = %s ORDER BY id LIMIT 1",
                    (inn,),
                )
                row = cur.fetchone()
                if row:
                    matched_id = row["id"]
                    client_name = row.get("name") or client_name
    actor = created_by or {}
    order_id = db_models.create_order(
        client_name or "Клиент фасадов",
        client_id=matched_id,
        notes="Просчёт фасадов №%s" % int(estimate_id),
        order_kind="facade",
        created_by_user_id=actor.get("id"),
        created_by_login=actor.get("login"),
        created_by_role=actor.get("role"),
    )
    order = detail.get("order") or {}
    meta = {
        "portal_estimate_id": int(estimate_id),
        "organization": client_name,
        "inn": inn,
        "login": detail.get("user_login") or "",
        "email": detail.get("email") or "",
        "order_no": detail.get("order_no") or "",
        "comment": detail.get("comment") or "",
    }
    items = [it for it in (order.get("items") or []) if isinstance(it, dict)]
    if not items:
        items = [{
            "pricing_total": detail.get("pricing_total") or 0,
            "pricing_breakdown": {},
            "qty": 1,
        }]
    products = [
        _new_facade_product(portal_item_to_facade_payload(item, meta))
        for item in items
    ]
    bundle = {"schema_version": 2, "products": products}
    db_models.update_order_blocks_calc(order_id, json.dumps(bundle, ensure_ascii=False))
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE facade_portal_estimates
                SET transferred_order_id = %s
                WHERE id = %s AND transferred_order_id IS NULL
                """,
                (int(order_id), int(estimate_id)),
            )
    return int(order_id)
