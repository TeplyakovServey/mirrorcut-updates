#!/usr/bin/env python3
import sys, tempfile, os
sys.stdout.reconfigure(encoding="utf-8")
import openpyxl
path = os.path.join(tempfile.gettempdir(), "mdm_priceRoznic.xlsx")
wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
ws = wb[wb.sheetnames[0]]
for row in ws.iter_rows(values_only=True):
    art = str(row[0] or "")
    if art.startswith("HP90HO") and "BL" in art:
        print(float(row[3]), art, "|", row[1])
wb.close()
