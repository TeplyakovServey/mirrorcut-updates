#!/usr/bin/env python3

# -*- coding: utf-8 -*-

"""CLI: разбор Excel-прайса МДМ без записи в БД (проверка сопоставления)."""

from __future__ import annotations



import argparse

import os

import sys



_THIS = os.path.dirname(os.path.abspath(__file__))

_MAIN = os.path.dirname(_THIS)

_ROOT = os.path.dirname(_MAIN)

for p in (_MAIN, _ROOT):

    if p not in sys.path:

        sys.path.insert(0, p)



from FASAD.mdm_pricelist_excel import parse_mdm_pricelist_excel  # noqa: E402

from FASAD.mdm_pricelist_link import discover_pricelist_xlsx_url, download_pricelist_xlsx  # noqa: E402





def main() -> int:

    parser = argparse.ArgumentParser(description="Проверка Excel-прайса МДМ")

    parser.add_argument("--file", help="Локальный xlsx")

    parser.add_argument("--discover", action="store_true", help="Только найти URL прайса")

    args = parser.parse_args()



    if args.discover:

        print(discover_pricelist_xlsx_url())

        return 0



    path = args.file

    if not path:

        path = download_pricelist_xlsx()

        print("downloaded:", path)



    rows, err = parse_mdm_pricelist_excel(path)

    if err:

        print("ERROR:", err)

        return 1

    print("rows:", len(rows))

    for row in rows[:5]:

        print(row.article, row.price, row.name[:60])

    return 0





if __name__ == "__main__":

    raise SystemExit(main())

