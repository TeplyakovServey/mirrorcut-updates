#!/usr/bin/env python3

# -*- coding: utf-8 -*-

"""

Обновление розничных цен МДМ из Excel-прайса (скачивание с CDN или локальный файл).



  python MAIN_PROJECT/scripts/update_mdm_prices_daily.py

  python MAIN_PROJECT/scripts/update_mdm_prices_daily.py --file C:\\path\\priceRoznic.xlsx

"""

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



from FASAD.mdm_price_sync import collect_mdm_price_tasks  # noqa: E402

from FASAD.mdm_pricelist_excel import (  # noqa: E402

    run_mdm_price_sync_auto,

    run_mdm_price_sync_from_excel,

)





def main() -> int:

    parser = argparse.ArgumentParser(description="Обновление цен МДМ из Excel-прайса")

    parser.add_argument(

        "--file",

        dest="excel_path",

        help="Локальный Excel-прайс МДМ (иначе скачивание с сайта)",

    )

    args = parser.parse_args()



    tasks = collect_mdm_price_tasks()

    if not tasks:

        print("Нет позиций со ссылкой mdm-complect.ru")

        return 0



    def on_log(line: str, kind: str) -> None:
        try:
            print(line)
        except UnicodeEncodeError:
            print(line.encode("cp1251", errors="replace").decode("cp1251"))



    if args.excel_path:

        stats = run_mdm_price_sync_from_excel(

            tasks,

            args.excel_path,

            on_log=on_log,

        )

    else:

        stats = run_mdm_price_sync_auto(tasks, on_log=on_log)



    print(

        "done: total=%s updated=%s unchanged=%s failed=%s"

        % (stats.total, stats.updated, stats.unchanged, stats.failed)

    )

    for err in stats.errors[:30]:

        print(" ", err)

    return 0 if stats.failed == 0 else 2





if __name__ == "__main__":

    raise SystemExit(main())

