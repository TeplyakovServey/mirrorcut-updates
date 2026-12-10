# -*- coding: utf-8 -*-
"""Немодальное окно прогресса обновления цен МДМ из Excel-прайса."""
from __future__ import annotations

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from FASAD.mdm_price_sync import collect_mdm_price_tasks
from FASAD.mdm_pricelist_excel import run_mdm_price_sync_auto, run_mdm_price_sync_from_excel

_LOG_COLORS = {
    "info": "#1565c0",
    "up": "#2e7d32",
    "down": "#c62828",
    "same": "#757575",
    "fail": "#c62828",
}


class _MdmSyncWorker(QThread):
    progress = pyqtSignal(int, int, str)
    log_line = pyqtSignal(str, str)
    finished_ok = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, excel_path: str | None = None, parent=None):
        super().__init__(parent)
        self._excel_path = (excel_path or "").strip() or None
        self._cancel = False

    def request_cancel(self):
        self._cancel = True

    def run(self):
        try:
            tasks = collect_mdm_price_tasks()
            if not tasks:
                self.finished_ok.emit(
                    {"total": 0, "updated": 0, "unchanged": 0, "failed": 0, "done": 0}
                )
                return

            if self._excel_path:
                stats = run_mdm_price_sync_from_excel(
                    tasks,
                    self._excel_path,
                    on_progress=lambda done, total, msg: self.progress.emit(done, total, msg),
                    on_log=lambda line, kind: self.log_line.emit(line, kind),
                    should_cancel=lambda: self._cancel,
                )
            else:
                stats = run_mdm_price_sync_auto(
                    tasks,
                    on_progress=lambda done, total, msg: self.progress.emit(done, total, msg),
                    on_log=lambda line, kind: self.log_line.emit(line, kind),
                    should_cancel=lambda: self._cancel,
                )

            self.finished_ok.emit(
                {
                    "total": stats.total,
                    "done": stats.done,
                    "updated": stats.updated,
                    "unchanged": stats.unchanged,
                    "failed": stats.failed,
                    "errors": stats.errors[:30],
                }
            )
        except Exception as exc:
            self.failed.emit(str(exc))


class MdmPricesSyncDialog(QDialog):
    """Окно прогресса: Excel-прайс МДМ (скачивание или файл пользователя)."""

    def __init__(self, parent=None, on_finished=None, excel_path: str | None = None):
        super().__init__(parent)
        self._on_finished_cb = on_finished
        self._worker = None
        self._collapsed = False
        self._details_height = 180
        self._excel_path = excel_path

        self.setWindowTitle("Обновление цен МДМ (Excel)")
        self.setWindowModality(Qt.NonModal)
        self.setWindowFlags(
            Qt.Window | Qt.WindowMinimizeButtonHint | Qt.WindowCloseButtonHint
        )
        self.setMinimumWidth(520)
        self._build_ui()
        self._start_worker()

    def _build_ui(self):
        root = QVBoxLayout(self)

        hint = (
            "Источник: файл «%s»"
            % self._excel_path
            if self._excel_path
            else "Источник: скачивание Excel-прайса с сайта МДМ (раздел «Прайс-листы»)"
        )
        self._lbl_hint = QLabel(hint)
        self._lbl_hint.setWordWrap(True)
        root.addWidget(self._lbl_hint)

        self._lbl_status = QLabel("Подготовка…")
        self._lbl_status.setWordWrap(True)
        root.addWidget(self._lbl_status)

        self._progress = QProgressBar()
        self._progress.setRange(0, 100)
        self._progress.setValue(0)
        root.addWidget(self._progress)

        self._details = QWidget()
        det_lay = QVBoxLayout(self._details)
        det_lay.setContentsMargins(0, 0, 0, 0)
        self._log = QTextEdit()
        self._log.setReadOnly(True)
        self._log.setMinimumHeight(self._details_height)
        det_lay.addWidget(self._log)
        root.addWidget(self._details)

        btn_row = QHBoxLayout()
        self.btn_collapse = QPushButton("Свернуть")
        self.btn_collapse.clicked.connect(self._toggle_collapse)
        btn_row.addWidget(self.btn_collapse)

        self.btn_cancel = QPushButton("Отмена")
        self.btn_cancel.clicked.connect(self._on_cancel)
        btn_row.addWidget(self.btn_cancel)

        btn_row.addStretch()
        self.btn_hide = QPushButton("Скрыть окно")
        self.btn_hide.clicked.connect(self.hide)
        btn_row.addWidget(self.btn_hide)
        root.addLayout(btn_row)

    def _toggle_collapse(self):
        self._collapsed = not self._collapsed
        self._details.setVisible(not self._collapsed)
        self.btn_collapse.setText("Развернуть" if self._collapsed else "Свернуть")
        self.adjustSize()

    def _start_worker(self):
        if self._worker and self._worker.isRunning():
            return
        self._worker = _MdmSyncWorker(self._excel_path, self)
        self._worker.progress.connect(self._on_progress)
        self._worker.log_line.connect(self._on_log)
        self._worker.finished_ok.connect(self._on_finished)
        self._worker.failed.connect(self._on_failed)
        self._worker.start()

    def _on_progress(self, done: int, total: int, msg: str):
        total = max(1, int(total or 1))
        pct = int(round(100.0 * float(done) / float(total)))
        self._progress.setValue(max(0, min(100, pct)))
        self._lbl_status.setText("Выполнено %s из %s\n%s" % (done, total, msg))

    def _on_log(self, line: str, kind: str):
        color = _LOG_COLORS.get(kind, _LOG_COLORS["info"])
        self._log.setTextColor(QColor(color))
        self._log.append(line)

    def _on_cancel(self):
        if self._worker and self._worker.isRunning():
            self._worker.request_cancel()
            self.btn_cancel.setEnabled(False)
            self._lbl_status.setText("Отмена после текущей позиции…")

    def _on_finished(self, stats: dict):
        self.btn_cancel.setEnabled(False)
        total = int(stats.get("total") or 0)
        if total <= 0:
            self._lbl_status.setText("Нет позиций со ссылкой на mdm-complect.ru")
            self._progress.setValue(0)
        else:
            self._progress.setValue(100)
            self._lbl_status.setText(
                "Готово: %s из %s\nобновлено %s · без изменений %s · ошибок %s"
                % (
                    stats.get("done", total),
                    total,
                    stats.get("updated", 0),
                    stats.get("unchanged", 0),
                    stats.get("failed", 0),
                )
            )
            for err in stats.get("errors") or []:
                self._on_log(err, "fail")
        if callable(self._on_finished_cb):
            try:
                self._on_finished_cb()
            except Exception:
                pass

    def _on_failed(self, message: str):
        self.btn_cancel.setEnabled(False)
        self._lbl_status.setText("Ошибка: %s" % message)
        self._on_log("ERROR: " + message, "fail")

    def closeEvent(self, event):
        if self._worker and self._worker.isRunning():
            self.hide()
            event.ignore()
            return
        super().closeEvent(event)
