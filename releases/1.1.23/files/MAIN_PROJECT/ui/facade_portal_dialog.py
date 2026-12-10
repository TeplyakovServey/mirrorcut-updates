# -*- coding: utf-8 -*-
"""Таблица отправленных просчётов фасадов с сайта."""
from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
)

from db import facade_portal


def _money(value) -> str:
    try:
        return "{:,}".format(int(round(float(value or 0)))).replace(",", " ")
    except (TypeError, ValueError):
        return "0"


_BREAKDOWN = (
    ("profile", "Профиль"),
    ("insert", "Наполнение"),
    ("edge", "Кромка"),
    ("hinges", "Петли"),
    ("hinge_drilling", "Присадка"),
    ("assembly", "Работа"),
    ("corners", "Уголки"),
    ("seal", "Уплотнитель"),
    ("packaging", "Упаковка"),
    ("holes", "Отверстия"),
    ("film", "Плёнка"),
    ("handle", "Ручка"),
)


class FacadeEstimatesDialog(QDialog):
    def __init__(self, parent=None, user=None):
        super().__init__(parent)
        self._user = user or {}
        self.setWindowTitle("Просчёты фасадов")
        self.resize(980, 560)
        layout = QVBoxLayout(self)
        self._status = QLabel("")
        layout.addWidget(self._status)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["Клиент", "Логин", "Дата", "Номер", "Позиции", "Сумма", "Статус", ""]
        )
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.cellDoubleClicked.connect(self._open_detail)
        layout.addWidget(self.table)
        self._rows = []
        self.reload()

    def reload(self):
        try:
            self._rows = facade_portal.list_submitted()
        except Exception as exc:
            self._rows = []
            self._status.setText("Не удалось загрузить просчёты: %s" % exc)
            self.table.setRowCount(0)
            return
        self._status.setText("Отправленные просчёты: %d" % len(self._rows))
        self.table.setRowCount(len(self._rows))
        for i, row in enumerate(self._rows):
            values = [
                row.get("organization_name") or "",
                row.get("user_login") or "",
                str(row.get("created_at") or "")[:16].replace("T", " "),
                row.get("order_no") or "",
                str(row.get("items_count") or 0),
                _money(row.get("pricing_total")) + " ₽",
                row.get("status") or "",
            ]
            for col, text in enumerate(values):
                item = QTableWidgetItem(text)
                item.setData(Qt.UserRole, int(row["id"]))
                self.table.setItem(i, col, item)
            btn = QPushButton("В работу")
            transferred = row.get("transferred_order_id")
            if transferred:
                btn.setText("В заказе %s" % transferred)
                btn.setEnabled(False)
            else:
                btn.clicked.connect(lambda _checked=False, est_id=int(row["id"]): self._to_work(est_id))
            self.table.setCellWidget(i, 7, btn)
        self.table.resizeColumnsToContents()

    def _row_id(self, row_index: int):
        item = self.table.item(row_index, 0)
        if not item:
            return None
        return item.data(Qt.UserRole)

    def _open_detail(self, row_index, _column):
        est_id = self._row_id(row_index)
        if not est_id:
            return
        try:
            detail = facade_portal.get_detail(int(est_id))
        except Exception as exc:
            QMessageBox.warning(self, "Просчёт", str(exc))
            return
        if not detail:
            QMessageBox.warning(self, "Просчёт", "Просчёт не найден")
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Заказ #%s" % est_id)
        dlg.resize(720, 560)
        box = QVBoxLayout(dlg)
        text = QTextEdit()
        text.setReadOnly(True)
        text.setPlainText(_detail_text(detail))
        box.addWidget(text)
        close = QPushButton("Закрыть")
        close.clicked.connect(dlg.accept)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(close)
        box.addLayout(row)
        dlg.exec_()

    def _to_work(self, estimate_id: int):
        try:
            order_id = facade_portal.transfer_to_order(estimate_id, created_by=self._user)
        except Exception as exc:
            QMessageBox.warning(self, "В работу", str(exc))
            return
        QMessageBox.information(self, "В работу", "Создан заказ №%s" % order_id)
        parent = self.parent()
        if parent is not None and hasattr(parent, "_load_orders"):
            try:
                parent._load_orders()
            except Exception:
                pass
        self.reload()


def _detail_text(detail: dict) -> str:
    order = detail.get("order") or {}
    lines = [
        "Клиент: %s" % (detail.get("organization_name") or ""),
        "Логин: %s" % (detail.get("user_login") or ""),
        "ИНН: %s" % (detail.get("inn") or "—"),
        "Email: %s" % (detail.get("email") or "—"),
        "Статус: %s" % (detail.get("status") or ""),
        "Создан: %s" % (detail.get("created_at") or ""),
        "№ у клиента: %s" % (detail.get("order_no") or "—"),
        "Дата заказа: %s" % (detail.get("order_date") or "—"),
    ]
    if detail.get("comment"):
        lines.append("Комментарий: %s" % detail.get("comment"))
    lines.append("Итого: %s ₽" % _money(detail.get("pricing_total")))
    lines.append("")
    for idx, item in enumerate(order.get("items") or [], start=1):
        if not isinstance(item, dict):
            continue
        title = item.get("profile_label") or item.get("profile") or "Позиция"
        color = item.get("profile_color") or ""
        lines.append(
            "%d. %s%s, фасад %s×%s мм, %s шт."
            % (
                idx,
                title,
                (", " + color) if color else "",
                item.get("height_mm") or "—",
                item.get("width_mm") or "—",
                item.get("qty") or 1,
            )
        )
        gw = item.get("glass_width_mm")
        gh = item.get("glass_height_mm")
        if gw in (None, "") or gh in (None, ""):
            try:
                from db.facade_portal import _glass_opening_mm

                opening = _glass_opening_mm(item)
            except Exception:
                opening = ()
            if len(opening) == 2:
                gw, gh = opening
        if gw not in (None, "") or gh not in (None, ""):
            lines.append("   Стекло: %s×%s мм" % (gw if gw not in (None, "") else "—", gh if gh not in (None, "") else "—"))
        material = " / ".join(
            str(x) for x in (item.get("material_type"), item.get("material_variant")) if x
        )
        if material:
            lines.append("   Наполнение: %s" % material)
        if item.get("hinge_mode") and item.get("hinge_mode") != "Без петель/присадки":
            lines.append("   Петли: %s" % item.get("hinge_mode"))
        breakdown = item.get("pricing_breakdown") or {}
        parts = []
        for key, label in _BREAKDOWN:
            amount = breakdown.get(key) or 0
            if amount:
                parts.append("%s %s ₽" % (label, _money(amount)))
        if parts:
            lines.append("   " + ", ".join(parts))
        if item.get("pricing_total"):
            lines.append("   Сумма: %s ₽" % _money(item.get("pricing_total")))
    return "\n".join(lines)
