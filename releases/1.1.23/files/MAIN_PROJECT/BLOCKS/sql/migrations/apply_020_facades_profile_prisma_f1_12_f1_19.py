#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Применить 020_facades_profile_prisma_f1_12_f1_19.sql к PostgreSQL."""
from __future__ import annotations

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BLOCKS = os.path.abspath(os.path.join(_HERE, "..", ".."))
_MAIN = os.path.abspath(os.path.join(_BLOCKS, ".."))
for p in (_BLOCKS, _MAIN):
    if p not in sys.path:
        sys.path.insert(0, p)

from calc.db_postgres import get_raw_connection  # noqa: E402


def _sql_statements(sql_text: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    dollar_depth = 0
    for line in sql_text.splitlines():
        if line.strip().startswith("--"):
            continue
        buf.append(line)
        dollar_depth = (dollar_depth + line.count("$$")) % 2
        if dollar_depth == 0 and line.rstrip().endswith(";"):
            block = "\n".join(buf).strip()
            if block:
                parts.append(block)
            buf = []
    if buf:
        block = "\n".join(buf).strip()
        if block:
            parts.append(block)
    return parts


def main() -> int:
    path = os.path.join(_HERE, "020_facades_profile_prisma_f1_12_f1_19.sql")
    with open(path, encoding="utf-8") as f:
        sql_text = f.read()
    conn = get_raw_connection()
    if not conn:
        print("ERROR: no PostgreSQL connection")
        return 1
    try:
        cur = conn.cursor()
        for stmt in _sql_statements(sql_text):
            cur.execute(stmt)
        conn.commit()
        cur.close()
        print("OK: 020_facades_profile_prisma_f1_12_f1_19")
        return 0
    except Exception as ex:
        conn.rollback()
        print("ERROR:", ex)
        return 1
    finally:
        try:
            conn.close()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
