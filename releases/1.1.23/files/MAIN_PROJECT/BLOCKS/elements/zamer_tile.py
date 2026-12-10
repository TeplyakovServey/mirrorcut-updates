# -*- coding: utf-8 -*-
"""Плитка «Замер»: адрес / КАД как у доставки, даты, файлы, сохранение."""
from __future__ import annotations

import os
import urllib.request
from typing import List, Optional

from PyQt5.QtCore import Qt, QDate, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QFont, QIcon, QIntValidator, QPixmap
from PyQt5.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpacerItem,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QDialog,
    QSizePolicy,
)

from calc import zamer_api_client
from calc.db_postgres import (
    fetch_blocks_zamer_files,
    get_raw_connection,
    insert_blocks_zamer,
    insert_blocks_zamer_file,
)
from calc.upload_client import upload_sketch_file
from elements.calc_tile_style import (
    TILE_SIDE_PX,
    grid_span_width,
    apply_service_tile_frame_fixed_width,
    style_compact_button,
    style_cost_label,
    style_tile_header,
)
from elements.delivery_dialog import DeliveryOutsideDialog
from calc.delivery_calc import (
    DELIVERY_TIER_CHOICES,
    default_delivery_tier_code,
    delivery_base_rub_from_tier_code,
    delivery_tariff_payload,
)


def _resolved_remote_url(url: str) -> str:
    return zamer_api_client.resolve_zamer_file_url(str(url or ""))


def _download_remote_bytes(url: str, timeout: int = 30) -> bytes:
    u = _resolved_remote_url(url)
    if not u:
        return b""
    try:
        return zamer_api_client.portal_fetch_url_bytes(u, timeout=timeout)
    except Exception:
        try:
            with urllib.request.urlopen(u, timeout=timeout) as r:
                return r.read()
        except Exception:
            return b""


class _PhoneLineEdit(QLineEdit):
    """Маска телефона: при клике курсор на первую цифру."""

    def focusInEvent(self, event):
        super().focusInEvent(event)
        QTimer.singleShot(0, self._cursor_to_first_digit)

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        QTimer.singleShot(0, self._cursor_to_first_digit)

    def _cursor_to_first_digit(self):
        t = self.text() or ""
        for i, ch in enumerate(t):
            if ch.isdigit():
                self.setCursorPosition(i)
                return
        self.setCursorPosition(4)


_SERVICE_TAB_KINDS = ("measure", "delivery", "install")
_SERVICE_TAB_LABELS = {"measure": "Замер", "delivery": "Доставка", "install": "Монтаж"}
_SERVICE_PAY_KEYS = {
    "measure": "Оплата замера",
    "delivery": "Оплата доставки",
    "install": "Оплата монтажа",
}
_TAB_STYLE_IDLE = (
    "QPushButton { background:#eceff1; color:#37474f; border:1px solid #b0bec5;"
    " border-radius:4px; padding:2px 8px; min-height:18px; font-size:7pt; }"
    "QPushButton:hover { background:#cfd8dc; }"
)
_TAB_STYLE_ON = (
    "QPushButton { background:#43a047; color:#ffffff; border:1px solid #2e7d32;"
    " border-radius:4px; padding:2px 8px; min-height:18px; font-weight:bold; font-size:7pt; }"
)
_TAB_STYLE_ACTIVE = (
    "QPushButton { background:#2e7d32; color:#ffffff; border:2px solid #1b5e20;"
    " border-radius:4px; padding:2px 8px; min-height:18px; font-weight:bold; font-size:7pt; }"
)


def _payment_text_from_zd(zd: dict, kind: str) -> str:
    zd = zd if isinstance(zd, dict) else {}
    key = _SERVICE_PAY_KEYS.get(kind, "")
    val = (zd.get(key) or "").strip() if key else ""
    if val:
        return val
    legacy = (zd.get("Оплата") or "").strip()
    return legacy or "не указано"


def _payment_paid_bool(text: str) -> bool:
    return (text or "").strip().lower() == "оплачено"


class _ThumbDialog(QDialog):
    def __init__(self, src: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Файл замера")
        self.resize(640, 640)
        lay = QVBoxLayout(self)
        img = QLabel()
        img.setAlignment(Qt.AlignCenter)
        pix = QPixmap()
        if src.startswith("http://") or src.startswith("https://"):
            raw = _download_remote_bytes(src, timeout=30)
            if raw:
                pix.loadFromData(raw)
        elif os.path.isfile(src):
            pix.load(src)
        if not pix.isNull():
            pix = pix.scaled(620, 620, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        img.setPixmap(pix)
        lay.addWidget(img)
        b = QPushButton("Закрыть")
        b.clicked.connect(self.accept)
        lay.addWidget(b)


def _zamer_service_type_code(measure: bool, install: bool, delivery: bool) -> str:
    """Короткий код услуги для колонки service_type (совместимость с вебом)."""
    if delivery and not measure and not install:
        return "delivery"
    if measure and install and delivery:
        return "mid"
    if measure and delivery and not install:
        return "m_d"
    if install and delivery and not measure:
        return "i_d"
    if measure and install:
        return "both"
    if install:
        return "install"
    if delivery:
        return "delivery"
    return "measure"


def _zamer_primary_file_kind(measure: bool, install: bool, delivery: bool) -> str:
    """Тип файла для blocks_zamer_file при загрузке из плитки."""
    if delivery and not measure and not install:
        return "delivery"
    if install and not measure and not delivery:
        return "install"
    return "measure"


class ZamerTile(QWidget):
    """Ширина 3 плитки; услуги «замер / доставка / монтаж» + выезд внутри/вне КАД."""

    saved = pyqtSignal()
    visitChanged = pyqtSignal()

    MODE_INSIDE = 1
    MODE_OUTSIDE = 2

    def __init__(self, client_strip, parent=None):
        super().__init__(parent)
        self._client_strip = client_strip
        self._zamer_id: Optional[int] = None
        self._local_paths: List[str] = []
        self._remote_urls: List[str] = []
        self._service_measure = False
        self._service_install = False
        self._service_delivery = False
        self._saved_checkbox_hide_measure = False
        self._saved_checkbox_hide_install = False
        self._saved_checkbox_hide_delivery = False
        self._visit_mode = self.MODE_INSIDE
        self._visit_data: dict = {}
        self._price_rub: Optional[int] = None
        self._price_lines: List[str] = []
        self._delivery_tier_code = default_delivery_tier_code(None)
        self._montage_price_manual: Optional[int] = None
        self._upload_thread: Optional[QThread] = None
        self._active_service_tab = "measure"

        # Три колонки сетки по ширине (раньше «замер» + отдельная плитка «доставка»).
        apply_service_tile_frame_fixed_width(self, grid_span_width(3))
        self.setFixedHeight(int(TILE_SIDE_PX))

        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(0)
        root.setAlignment(Qt.AlignTop)

        lf = QFont("Arial", 7)

        def _compact_h(w, h: int = 17) -> None:
            w.setFixedHeight(h)
            w.setMaximumHeight(h)

        self._tab_buttons = {}
        row_tabs = QHBoxLayout()
        row_tabs.setSpacing(2)
        row_tabs.setContentsMargins(0, 0, 0, 0)
        for kind in _SERVICE_TAB_KINDS:
            btn = QPushButton(_SERVICE_TAB_LABELS[kind])
            btn.setFont(lf)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, k=kind: self._on_service_tab_clicked(k))
            self._tab_buttons[kind] = btn
            row_tabs.addWidget(btn)
        row_tabs.addStretch(1)
        root.addLayout(row_tabs)

        # Скрытые чекбоксы — совместимость с диалогами сводки / фасада.
        self.chk_measure = QCheckBox("замер")
        self.chk_install = QCheckBox("монтаж")
        self.chk_delivery = QCheckBox("доставка")
        for c in (self.chk_measure, self.chk_install, self.chk_delivery):
            c.hide()
            c.toggled.connect(self._on_service_toggled)

        self._addr_in = QLineEdit()
        self._addr_in.setPlaceholderText("Адрес (КАД)")
        self._addr_in.setFont(lf)
        _compact_h(self._addr_in)

        self.btn_map = QPushButton("Карта…")
        style_compact_button(self.btn_map)
        self.btn_map.setStyleSheet(
            self.btn_map.styleSheet()
            + " QPushButton { padding: 0px 4px; margin: 0px; min-height: 14px; max-height: 14px; }"
        )
        _compact_h(self.btn_map, 14)
        self.btn_map.clicked.connect(self._open_outside_dialog)

        self.lbl_visit = QLabel("—")
        self.lbl_visit.setWordWrap(True)
        self.lbl_visit.setFont(lf)
        self.lbl_visit.setMinimumHeight(14)
        self.lbl_visit.setMaximumHeight(34)
        style_cost_label(self.lbl_visit)

        self._grp_visit = QButtonGroup(self)
        self._rb_in = QRadioButton("В пределах КАД")
        self._rb_out = QRadioButton("Вне КАД")
        for r in (self._rb_in, self._rb_out):
            r.setFont(lf)
            r.setStyleSheet(
                "QRadioButton { margin: 0; padding: 0; spacing: 2px; min-height: 15px; max-height: 15px; }"
            )
            self._grp_visit.addButton(r)
        self._rb_in.setChecked(True)
        self._addr_in.textChanged.connect(self._on_inside_addr)

        row_kad_rb = QHBoxLayout()
        row_kad_rb.setSpacing(6)
        row_kad_rb.setContentsMargins(0, 0, 0, 0)
        row_kad_rb.addWidget(self._rb_in)
        row_kad_rb.addWidget(self._rb_out)
        row_kad_rb.addStretch(1)

        kad_inner = QWidget()
        kad_inner.setObjectName("ServiceTileBody")
        kad_inner.setAttribute(Qt.WA_StyledBackground, True)
        kad_lay = QVBoxLayout(kad_inner)
        kad_lay.setContentsMargins(0, 0, 0, 0)
        kad_lay.setSpacing(0)
        kad_lay.addWidget(self._addr_in)
        kad_lay.addWidget(self.btn_map)
        kad_lay.addWidget(self.lbl_visit)
        self._kad_widget = kad_inner

        self._combo_delivery_tariff = QComboBox()
        self._combo_delivery_tariff.setFont(lf)
        for _code, _rub, label in DELIVERY_TIER_CHOICES:
            self._combo_delivery_tariff.addItem(label, _code)
        self._combo_delivery_tariff.setToolTip(
            "Базовая стоимость доставки в пределах КАД (и база за пределами КАД до пробега)"
        )
        self._combo_delivery_tariff.currentIndexChanged.connect(self._on_delivery_tariff_changed)
        _compact_h(self._combo_delivery_tariff)

        left_col = QVBoxLayout()
        left_col.setSpacing(0)
        left_col.setContentsMargins(0, 0, 2, 0)
        left_col.addLayout(row_kad_rb)
        left_col.addWidget(self._combo_delivery_tariff)
        row_montage = QHBoxLayout()
        row_montage.setSpacing(2)
        row_montage.setContentsMargins(0, 0, 0, 0)
        _lm = QLabel("Монтаж ₽")
        _lm.setFont(lf)
        _lm.setContentsMargins(0, 0, 0, 0)
        self._edit_montage_price = QLineEdit()
        self._edit_montage_price.setFont(lf)
        self._edit_montage_price.setValidator(QIntValidator(0, 9999999, self))
        self._edit_montage_price.setPlaceholderText("ручной ввод")
        self._edit_montage_price.setMaximumWidth(72)
        _compact_h(self._edit_montage_price)
        self._edit_montage_price.textChanged.connect(self._on_montage_price_changed)
        row_montage.addWidget(_lm)
        row_montage.addWidget(self._edit_montage_price)
        row_montage.addStretch(1)
        self._montage_row_widget = QWidget()
        self._montage_row_widget.setFixedHeight(17)
        self._montage_row_widget.setLayout(row_montage)
        left_col.addWidget(self._montage_row_widget)
        left_col.addWidget(kad_inner)

        self._left_stack = QStackedWidget()
        self._left_stack.setMaximumHeight(0)
        self._left_stack.hide()

        self.edit_addr = QLineEdit()
        self.edit_addr.setPlaceholderText("Адрес объекта (общий)")
        self.edit_addr.setFont(lf)
        self.edit_addr.setMaximumWidth(188)
        _compact_h(self.edit_addr)

        self.chk_match_addr = QCheckBox("Как у клиента")
        self.chk_match_addr.setFont(lf)
        self.chk_match_addr.setStyleSheet("QCheckBox { margin: 0; padding: 0; spacing: 2px; }")
        self.chk_match_addr.toggled.connect(self._on_match_addr_toggled)

        row_addr = QHBoxLayout()
        row_addr.setSpacing(2)
        row_addr.setContentsMargins(0, 0, 0, 0)
        row_addr.addWidget(self.edit_addr, 0)
        row_addr.addWidget(self.chk_match_addr, 0)
        row_addr.addStretch(1)

        self.dt_from = QDateEdit()
        self.dt_to = QDateEdit()
        for d in (self.dt_from, self.dt_to):
            d.setCalendarPopup(True)
            d.setDisplayFormat("dd.MM.yy")
            d.setDate(QDate.currentDate())
            d.setFont(lf)
            d.setFixedWidth(68)
            _compact_h(d)

        self.phone = _PhoneLineEdit()
        self.phone.setInputMask("+7 (000) 000-00-00;_")
        self.phone.setFont(lf)
        self.phone.setMaximumWidth(108)
        _compact_h(self.phone)

        self.chk_match = QCheckBox("Как у клиента")
        self.chk_match.setFont(lf)
        self.chk_match.setStyleSheet("QCheckBox { margin: 0; padding: 0; spacing: 2px; }")
        self.chk_match.toggled.connect(self._on_match_toggled)

        self.extra = QTextEdit()
        self.extra.setFixedHeight(30)
        self.extra.setMaximumHeight(30)
        self.extra.setFont(lf)
        self.extra.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        row_dates = QHBoxLayout()
        row_dates.setSpacing(2)
        row_dates.setContentsMargins(0, 0, 0, 0)
        _ls = QLabel("С")
        _ls.setFont(lf)
        _lp = QLabel("По")
        _lp.setFont(lf)
        row_dates.addWidget(_ls)
        row_dates.addWidget(self.dt_from)
        row_dates.addWidget(_lp)
        row_dates.addWidget(self.dt_to)
        row_dates.addStretch(1)

        row_phone = QHBoxLayout()
        row_phone.setSpacing(2)
        row_phone.setContentsMargins(0, 0, 0, 0)
        _lt = QLabel("Тел.")
        _lt.setFont(lf)
        row_phone.addWidget(_lt, 0, Qt.AlignVCenter)
        row_phone.addWidget(self.phone, 0, Qt.AlignVCenter)
        row_phone.addStretch(1)
        row_phone.addWidget(self.chk_match, 0, Qt.AlignVCenter)

        row_files = QHBoxLayout()
        row_files.setSpacing(2)
        row_files.setContentsMargins(0, 0, 0, 0)
        self.btn_files = QPushButton("Файлы…")
        self.btn_files.setToolTip("Выбрать файлы — загрузка на сервер в фоне")
        self.btn_files.setFont(lf)
        _compact_h(self.btn_files, 16)
        self.btn_files.clicked.connect(self._pick_files)
        row_files.addWidget(self.btn_files)
        self.chk_paid_measure = QCheckBox("замер оплачен")
        self.chk_paid_delivery = QCheckBox("доставка оплачена")
        self.chk_paid_install = QCheckBox("монтаж оплачен")
        for c in (self.chk_paid_measure, self.chk_paid_delivery, self.chk_paid_install):
            c.setFont(lf)
            c.setStyleSheet("QCheckBox { margin: 0; padding: 0; spacing: 2px; }")
            c.toggled.connect(self._on_paid_checkbox_toggled)
        row_files.addWidget(self.chk_paid_measure)
        row_files.addWidget(self.chk_paid_delivery)
        row_files.addWidget(self.chk_paid_install)
        self.lbl_upload_status = QLabel("")
        self.lbl_upload_status.setFont(lf)
        row_files.addWidget(self.lbl_upload_status, 1)

        # Скрытый комбо для совместимости со старыми вызовами.
        self._oplata = QComboBox()
        self._oplata.addItems(["не указано", "оплачено", "не оплачено"])
        self._oplata.hide()

        right_col = QVBoxLayout()
        right_col.setSpacing(0)
        right_col.setContentsMargins(2, 0, 0, 0)
        row_extra = QHBoxLayout()
        row_extra.setSpacing(2)
        row_extra.setContentsMargins(0, 0, 0, 0)
        _ld = QLabel("Доп.")
        _ld.setFont(lf)
        row_extra.addWidget(_ld)
        row_extra.addWidget(self.extra, 1)

        right_col.addLayout(row_addr)
        right_col.addLayout(row_dates)
        right_col.addLayout(row_phone)
        right_col.addLayout(row_extra)
        right_col.addLayout(row_files)

        self._thumb_scroll = QScrollArea()
        self._thumb_scroll.setObjectName("ZamerThumbScroll")
        self._thumb_scroll.setAttribute(Qt.WA_StyledBackground, True)
        self._thumb_scroll.setFixedHeight(16)
        self._thumb_scroll.setWidgetResizable(True)
        self._thumb_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._thumb_host = QWidget()
        self._thumb_lay = QHBoxLayout(self._thumb_host)
        self._thumb_lay.setContentsMargins(0, 0, 0, 0)
        self._thumb_scroll.setWidget(self._thumb_host)
        self._thumb_scroll.setVisible(False)
        right_col.addWidget(self._thumb_scroll)

        split = QHBoxLayout()
        split.setSpacing(4)
        split.setContentsMargins(0, 0, 0, 0)
        lw = QWidget()
        lw.setObjectName("ZamerSplitLeft")
        lw.setAttribute(Qt.WA_StyledBackground, True)
        lw.setLayout(left_col)
        lw.setMinimumWidth(168)
        rw = QWidget()
        rw.setObjectName("ZamerSplitRight")
        rw.setAttribute(Qt.WA_StyledBackground, True)
        rw.setLayout(right_col)
        self._right_panel = rw
        split.addWidget(lw, 0)
        split.addWidget(rw, 1)
        self._body_widget = QWidget()
        self._body_widget.setLayout(split)
        root.addWidget(self._body_widget, 1)
        self._empty_bottom_spacer = QSpacerItem(
            0, 0, QSizePolicy.Minimum, QSizePolicy.Expanding
        )
        root.addItem(self._empty_bottom_spacer)

        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

        self._visit_data = {
            "Адрес": "",
            "Внутри КАД": True,
            "Расстояние до КАД": None,
            "Расстояние маршрута м": None,
            "lat": None,
            "lon": None,
            "Маршрут координаты": None,
            **delivery_tariff_payload(self._delivery_tier_code),
        }
        self._grp_visit.buttonClicked.connect(lambda _b: self._on_visit_radio_changed())
        self.edit_addr.textChanged.connect(self._sync_addr_lines)

        self._poll = QTimer(self)
        self._poll.setInterval(12000)
        self._poll.timeout.connect(self._poll_files)

        self._montage_recalc_timer = QTimer(self)
        self._montage_recalc_timer.setSingleShot(True)
        self._montage_recalc_timer.setInterval(350)
        self._montage_recalc_timer.timeout.connect(self.visitChanged.emit)

        self._visit_mode = self.MODE_INSIDE
        self._apply_visit_ui()
        self._refresh_visit_lbl()

        cs = self._client_strip
        if cs is not None and hasattr(cs, "clientIdentityChanged"):
            cs.clientIdentityChanged.connect(self._on_client_strip_identity_changed)
        self._sync_delivery_tariff_combo_from_code(self._delivery_tier_code)
        self._sync_service_tab_styles()
        self._refresh_paid_checkboxes_visibility()

    def _service_enabled(self, kind: str) -> bool:
        if kind == "measure":
            return bool(self._service_measure)
        if kind == "install":
            return bool(self._service_install)
        if kind == "delivery":
            return bool(self._service_delivery)
        return False

    def _set_service_enabled(self, kind: str, on: bool) -> None:
        on = bool(on)
        if kind == "measure":
            self._service_measure = on
            self.chk_measure.blockSignals(True)
            self.chk_measure.setChecked(on)
            self.chk_measure.blockSignals(False)
        elif kind == "install":
            self._service_install = on
            self.chk_install.blockSignals(True)
            self.chk_install.setChecked(on)
            self.chk_install.blockSignals(False)
        elif kind == "delivery":
            self._service_delivery = on
            self.chk_delivery.blockSignals(True)
            self.chk_delivery.setChecked(on)
            self.chk_delivery.blockSignals(False)

    def _on_service_tab_clicked(self, kind: str) -> None:
        if kind not in _SERVICE_TAB_KINDS:
            return
        if self._service_enabled(kind):
            if self._active_service_tab == kind:
                self._set_service_enabled(kind, False)
                if self.has_any_service():
                    for k in _SERVICE_TAB_KINDS:
                        if self._service_enabled(k):
                            self._active_service_tab = k
                            break
            else:
                self._active_service_tab = kind
        else:
            self._set_service_enabled(kind, True)
            self._active_service_tab = kind
        self._apply_visit_ui()
        self._refresh_visit_lbl()
        self._sync_service_tab_styles()
        self._refresh_paid_checkboxes_visibility()
        self.visitChanged.emit()

    def _sync_service_tab_styles(self) -> None:
        for kind, btn in self._tab_buttons.items():
            if not btn.isVisible():
                continue
            if self._active_service_tab == kind and self._service_enabled(kind):
                btn.setStyleSheet(_TAB_STYLE_ACTIVE)
            elif self._service_enabled(kind):
                btn.setStyleSheet(_TAB_STYLE_ON)
            else:
                btn.setStyleSheet(_TAB_STYLE_IDLE)

    def _on_paid_checkbox_toggled(self, _on: bool = False) -> None:
        self.visitChanged.emit()

    def _refresh_paid_checkboxes_visibility(self) -> None:
        self.chk_paid_measure.setVisible(self._service_measure)
        self.chk_paid_delivery.setVisible(self._service_delivery)
        self.chk_paid_install.setVisible(self._service_install)

    def _load_payment_checkboxes_from_zd(self, zd: dict) -> None:
        zd = zd if isinstance(zd, dict) else {}
        pairs = (
            ("measure", self.chk_paid_measure),
            ("delivery", self.chk_paid_delivery),
            ("install", self.chk_paid_install),
        )
        for kind, chk in pairs:
            chk.blockSignals(True)
            chk.setChecked(_payment_paid_bool(_payment_text_from_zd(zd, kind)))
            chk.blockSignals(False)

    def _write_payment_fields_to_zd(self, zd: dict) -> None:
        mapping = (
            ("measure", self.chk_paid_measure, self._service_measure),
            ("delivery", self.chk_paid_delivery, self._service_delivery),
            ("install", self.chk_paid_install, self._service_install),
        )
        legacy = "не указано"
        for kind, chk, enabled in mapping:
            key = _SERVICE_PAY_KEYS[kind]
            if enabled:
                val = "оплачено" if chk.isChecked() else "не указано"
                zd[key] = val
                if val == "оплачено":
                    legacy = "оплачено"
            else:
                zd.pop(key, None)
        zd["Оплата"] = legacy
        self._oplata.blockSignals(True)
        self._oplata.setCurrentText(legacy)
        self._oplata.blockSignals(False)

    def _sync_delivery_tariff_combo_from_code(self, code: str) -> None:
        code = str(code or "").strip().lower()
        self._combo_delivery_tariff.blockSignals(True)
        for i in range(self._combo_delivery_tariff.count()):
            if self._combo_delivery_tariff.itemData(i) == code:
                self._combo_delivery_tariff.setCurrentIndex(i)
                break
        self._combo_delivery_tariff.blockSignals(False)

    def _on_delivery_tariff_changed(self, _idx: int = 0) -> None:
        data = self._combo_delivery_tariff.currentData()
        self._delivery_tier_code = str(data or default_delivery_tier_code(None))
        if isinstance(self._visit_data, dict):
            self._visit_data.update(delivery_tariff_payload(self._delivery_tier_code))
        self._refresh_visit_lbl()
        self.visitChanged.emit()

    def get_delivery_base_rub(self) -> int:
        return delivery_base_rub_from_tier_code(self._delivery_tier_code)

    def get_delivery_tariff_fields(self) -> dict:
        return delivery_tariff_payload(self._delivery_tier_code)

    def _on_client_strip_identity_changed(self) -> None:
        tier = None
        cs = self._client_strip
        if cs is None:
            return
        try:
            pl = cs.get_payload() if hasattr(cs, "get_payload") else {}
            cid = pl.get("id") if isinstance(pl, dict) else None
            if cid:
                from db import models as db_models

                row = db_models.get_client_by_id(int(cid)) or {}
                tier = row.get("pricing_tier")
        except Exception:
            tier = None
        code = default_delivery_tier_code(tier)
        self._delivery_tier_code = code
        self._sync_delivery_tariff_combo_from_code(code)
        if isinstance(self._visit_data, dict):
            self._visit_data.update(delivery_tariff_payload(code))
        self.sync_matches_client_from_db()
        self.sync_matches_address_from_db()
        self.visitChanged.emit()

    def has_any_service(self) -> bool:
        return bool(self._service_measure or self._service_install or self._service_delivery)

    def _on_service_toggled(self, _on: bool):
        self._service_measure = bool(self.chk_measure.isChecked())
        self._service_install = bool(self.chk_install.isChecked())
        self._service_delivery = bool(self.chk_delivery.isChecked())
        if self.has_any_service() and not self._service_enabled(self._active_service_tab):
            for k in _SERVICE_TAB_KINDS:
                if self._service_enabled(k):
                    self._active_service_tab = k
                    break
        self._apply_visit_ui()
        self._refresh_visit_lbl()
        self._sync_service_tab_styles()
        self._refresh_paid_checkboxes_visibility()
        self.visitChanged.emit()

    def _on_montage_price_changed(self, _text: str = "") -> None:
        raw = (self._edit_montage_price.text() or "").strip()
        try:
            self._montage_price_manual = int(raw) if raw else None
        except ValueError:
            self._montage_price_manual = None
        self._montage_recalc_timer.start()

    def get_montage_price_rub(self) -> Optional[int]:
        if self._montage_price_manual is not None:
            return int(self._montage_price_manual)
        raw = (self._edit_montage_price.text() or "").strip()
        if raw:
            try:
                return int(raw)
            except ValueError:
                pass
        return None

    @staticmethod
    def _phone_filled(phone_widget: QLineEdit) -> bool:
        ph = (phone_widget.text() or "").replace("_", "").strip()
        digits = "".join(ch for ch in ph if ch.isdigit())
        return len(digits) >= 10

    def validate_for_order(self) -> tuple:
        """(ok, message) — адрес и телефон обязательны при любой выбранной услуге."""
        if not self.has_any_service():
            return True, ""
        addr = self._current_save_address()
        if not addr:
            return False, "Укажите адрес для замера / доставки / монтажа."
        if not self._phone_filled(self.phone):
            return False, "Укажите телефон клиента для замера / доставки / монтажа."
        if self._service_install and self.get_montage_price_rub() is None:
            return False, "Укажите стоимость монтажа (₽)."
        if not self.is_configured_for_visit_price():
            return False, "Укажите адрес на карте (для адреса вне КАД)."
        return True, ""

    def _on_visit_radio_changed(self):
        if not self.has_any_service():
            self._apply_visit_ui()
            self._refresh_visit_lbl()
            self.visitChanged.emit()
            return
        prev = self._visit_mode
        if self._rb_in.isChecked():
            self._visit_mode = self.MODE_INSIDE
            if prev != self.MODE_INSIDE:
                self._addr_in.blockSignals(True)
                self._addr_in.clear()
                self._addr_in.blockSignals(False)
            tariff = delivery_tariff_payload(self._delivery_tier_code)
            self._visit_data = {
                "Адрес": (self._addr_in.text() or "").strip(),
                "Внутри КАД": True,
                "Расстояние до КАД": None,
                "Расстояние маршрута м": None,
                "lat": None,
                "lon": None,
                "Маршрут координаты": None,
                **tariff,
            }
            self.edit_addr.blockSignals(True)
            self.edit_addr.setText(self._visit_data["Адрес"])
            self.edit_addr.blockSignals(False)
            self._price_rub = None
            self._price_lines = []
        else:
            self._visit_mode = self.MODE_OUTSIDE
            if not self._visit_data or self._visit_data.get("Внутри КАД"):
                tariff = delivery_tariff_payload(self._delivery_tier_code)
                self._visit_data = {
                    "Адрес": "",
                    "Внутри КАД": False,
                    "Расстояние до КАД": None,
                    "Расстояние маршрута м": None,
                    "lat": None,
                    "lon": None,
                    "Маршрут координаты": None,
                    **tariff,
                }
            self._price_rub = None
            self._price_lines = []
            QTimer.singleShot(0, self._open_outside_dialog)
        self._apply_visit_ui()
        self._refresh_visit_lbl()
        self.visitChanged.emit()

    def _on_inside_addr(self, text: str):
        if self._visit_mode != self.MODE_INSIDE or not self.has_any_service():
            return
        t = (text or "").strip()
        if not isinstance(self._visit_data, dict):
            self._visit_data = {}
        self._visit_data["Адрес"] = t
        self.edit_addr.blockSignals(True)
        self.edit_addr.setText(t)
        self.edit_addr.blockSignals(False)

    def _sync_addr_lines(self, text: str):
        if not self.has_any_service():
            return
        if self._visit_mode == self.MODE_INSIDE:
            self._addr_in.blockSignals(True)
            self._addr_in.setText((text or "").strip())
            self._addr_in.blockSignals(False)
            self._on_inside_addr(self._addr_in.text())

    def _sync_montage_price_visibility(self) -> None:
        show_montage = self.has_any_service() and self._service_install
        if hasattr(self, "_montage_row_widget"):
            self._montage_row_widget.setVisible(show_montage)

    def _apply_visit_ui(self):
        active = self.has_any_service()
        if hasattr(self, "_body_widget"):
            self._body_widget.setVisible(active)
        if hasattr(self, "_empty_bottom_spacer"):
            if active:
                self._empty_bottom_spacer.changeSize(
                    0, 0, QSizePolicy.Minimum, QSizePolicy.Ignored
                )
            else:
                self._empty_bottom_spacer.changeSize(
                    0, 0, QSizePolicy.Minimum, QSizePolicy.Expanding
                )
            lay = self.layout()
            if lay is not None:
                lay.invalidate()
        self._kad_widget.setVisible(active)
        if hasattr(self, "_right_panel"):
            self._right_panel.setVisible(active)
        tab = self._active_service_tab if active else ""
        show_tariff = active and tab == "delivery" and self._service_delivery
        self._combo_delivery_tariff.setVisible(show_tariff)
        show_montage = active and tab == "install" and self._service_install
        if hasattr(self, "_montage_row_widget"):
            self._montage_row_widget.setVisible(show_montage)
        if not active:
            self._sync_service_tab_styles()
            return
        inside = self._visit_mode == self.MODE_INSIDE
        self._addr_in.setVisible(inside)
        self.btn_map.setVisible(True)
        self.btn_map.setToolTip(
            "Открыть карту и указать адрес / маршрут (вне КАД — с расчётом км)"
        )
        if inside:
            addr = ""
            if isinstance(self._visit_data, dict):
                addr = (self._visit_data.get("Адрес") or "").strip()
            self._addr_in.blockSignals(True)
            self._addr_in.setText(addr)
            self._addr_in.blockSignals(False)
        self._sync_service_tab_styles()

    def _open_outside_dialog(self):
        if not self.has_any_service():
            return
        initial = dict(self._visit_data) if isinstance(self._visit_data, dict) else {}
        dlg = DeliveryOutsideDialog(
            initial or None,
            self,
            window_title="Адрес и маршрут",
        )
        if dlg.exec_() == QDialog.Accepted:
            self._visit_data = dlg.get_result()
            if bool(self._visit_data.get("Внутри КАД")):
                self._visit_mode = self.MODE_INSIDE
                self._rb_in.setChecked(True)
            else:
                self._visit_mode = self.MODE_OUTSIDE
                self._rb_out.setChecked(True)
            addr = (self._visit_data.get("Адрес") or "").strip()
            self.edit_addr.blockSignals(True)
            self.edit_addr.setText(addr)
            self.edit_addr.blockSignals(False)
            self._apply_visit_ui()
            self._refresh_visit_lbl()
            self.visitChanged.emit()

    def _refresh_visit_lbl(self):
        if not self.has_any_service():
            self.lbl_visit.setText("")
            return
        if self._visit_mode == self.MODE_INSIDE:
            parts = []
            if self._price_lines:
                parts.extend(self._price_lines)
            elif self._price_rub is not None:
                parts.append("Итого выезд: %s ₽" % self._price_rub)
            if parts:
                self.lbl_visit.setText("В пределах КАД · " + " · ".join(parts))
            else:
                self.lbl_visit.setText("В пределах КАД")
            return
        parts = []
        addr = (self._visit_data.get("Адрес") or "").strip() if isinstance(self._visit_data, dict) else ""
        if addr:
            parts.append(addr[:48] + ("…" if len(addr) > 50 else ""))
        dkm = self._visit_data.get("Расстояние до КАД") if isinstance(self._visit_data, dict) else None
        if dkm is not None:
            parts.append("до КАД %s км" % dkm)
        dm = self._visit_data.get("Расстояние маршрута м") if isinstance(self._visit_data, dict) else None
        if dm is not None:
            try:
                parts.append("маршрут %.1f км" % (float(dm) / 1000.0))
            except (TypeError, ValueError):
                pass
        if self._price_lines:
            parts.extend(self._price_lines)
        elif self._price_rub is not None:
            parts.append("Итого: %s ₽" % self._price_rub)
        elif self._visit_mode == self.MODE_OUTSIDE and dkm is None:
            parts.append("Укажите точку на карте")
        self.lbl_visit.setText(" · ".join(parts) if parts else "—")

    def set_visit_price_detail(self, rub: Optional[int], lines: Optional[List[str]] = None):
        self._price_rub = rub
        self._price_lines = list(lines) if lines else []
        self._refresh_visit_lbl()

    def is_configured_for_visit_price(self) -> bool:
        if not self.has_any_service():
            return False
        if self._visit_mode == self.MODE_INSIDE:
            return True
        return self._visit_data.get("Расстояние до КАД") is not None if isinstance(self._visit_data, dict) else False

    def to_selected_block(self) -> dict:
        if not self.has_any_service():
            return {"Активирован": False, "Данные": None}
        visit = dict(self._visit_data) if isinstance(self._visit_data, dict) else {}
        visit.update(delivery_tariff_payload(self._delivery_tier_code))
        vd = {
            "Замер": bool(self._service_measure),
            "Монтаж": bool(self._service_install),
            "Доставка": bool(self._service_delivery),
            "Адрес": (self.edit_addr.text() or "").strip(),
            "Данные выезда": visit,
            "date_from": self.dt_from.date().toString("yyyy-MM-dd"),
            "date_to": self.dt_to.date().toString("yyyy-MM-dd"),
            "phone": (self.phone.text() or "").replace("_", "").strip(),
            "extra_text": self.extra.toPlainText().strip(),
            "matches_client": self.chk_match.isChecked(),
            "matches_client_address": self.chk_match_addr.isChecked(),
        }
        self._write_payment_fields_to_zd(vd)
        mp = self.get_montage_price_rub()
        if mp is not None:
            vd["Монтаж цена"] = int(mp)
        if self._zamer_id is not None:
            vd["portal_zamer_id"] = int(self._zamer_id)
        return {"Активирован": True, "Данные": vd}

    def apply_saved_block(self, blk) -> None:
        if not isinstance(blk, dict) or not blk.get("Активирован"):
            return
        zd = blk.get("Данные")
        if not isinstance(zd, dict):
            return
        op = (zd.get("Оплата") or "").strip()
        if op in ("оплачено", "не оплачено", "не указано"):
            self._oplata.blockSignals(True)
            self._oplata.setCurrentText(op)
            self._oplata.blockSignals(False)
        self._load_payment_checkboxes_from_zd(zd)
        zid = zd.get("portal_zamer_id")
        if zid is not None:
            try:
                self._zamer_id = int(zid)
            except (TypeError, ValueError):
                pass
        addr = (zd.get("Адрес") or "").strip()
        self.edit_addr.blockSignals(True)
        self.edit_addr.setText(addr)
        self.edit_addr.blockSignals(False)
        df = (zd.get("date_from") or "").strip()
        dt = (zd.get("date_to") or "").strip()
        if df:
            d0 = QDate.fromString(df[:10], "yyyy-MM-dd")
            if d0.isValid():
                self.dt_from.setDate(d0)
        if dt:
            d1 = QDate.fromString(dt[:10], "yyyy-MM-dd")
            if d1.isValid():
                self.dt_to.setDate(d1)
        ph = (zd.get("phone") or "").strip()
        if ph:
            self.phone.setText(ph)
        ex = (zd.get("extra_text") or "").strip()
        if ex:
            self.extra.setPlainText(ex)
        self.chk_match.blockSignals(True)
        self.chk_match.setChecked(bool(zd.get("matches_client")))
        self.chk_match.blockSignals(False)
        self.chk_match_addr.blockSignals(True)
        self.chk_match_addr.setChecked(bool(zd.get("matches_client_address")))
        self.chk_match_addr.blockSignals(False)
        vd = zd.get("Данные выезда")
        if isinstance(vd, dict) and vd:
            self._visit_data = dict(vd)
            tier_code = vd.get("Тариф")
            if tier_code:
                self._delivery_tier_code = str(tier_code)
                self._sync_delivery_tariff_combo_from_code(self._delivery_tier_code)
        zm, im, dl = zd.get("Замер"), zd.get("Монтаж"), zd.get("Доставка")
        self._saved_checkbox_hide_measure = zm is True
        self._saved_checkbox_hide_install = im is True
        self._saved_checkbox_hide_delivery = dl is True
        self._service_measure = bool(zm)
        self._service_install = bool(im)
        self._service_delivery = bool(dl)
        # Старые сохранения без ключей услуг — по умолчанию включён замер; чекбокс не скрываем (ещё не «уже в заказе»).
        keys_absent = ("Замер" not in zd) and ("Монтаж" not in zd) and ("Доставка" not in zd)
        if keys_absent and not bool(zd.get("Без замера")):
            self._service_measure = True
            self._saved_checkbox_hide_measure = False
        self.chk_measure.blockSignals(True)
        self.chk_install.blockSignals(True)
        self.chk_delivery.blockSignals(True)
        self.chk_measure.setChecked(self._service_measure)
        self.chk_install.setChecked(self._service_install)
        self.chk_delivery.setChecked(self._service_delivery)
        self.chk_measure.blockSignals(False)
        self.chk_install.blockSignals(False)
        self.chk_delivery.blockSignals(False)
        if self._service_measure:
            self._active_service_tab = "measure"
        elif self._service_delivery:
            self._active_service_tab = "delivery"
        elif self._service_install:
            self._active_service_tab = "install"
        mp = zd.get("Монтаж цена")
        self._edit_montage_price.blockSignals(True)
        if mp is not None:
            try:
                self._edit_montage_price.setText(str(int(mp)))
                self._montage_price_manual = int(mp)
            except (TypeError, ValueError):
                self._edit_montage_price.clear()
                self._montage_price_manual = None
        else:
            self._edit_montage_price.clear()
            self._montage_price_manual = None
        self._edit_montage_price.blockSignals(False)
        if (zd.get("Данные выезда") or {}).get("Внутри КАД", True):
            self._grp_visit.blockSignals(True)
            self._rb_in.setChecked(True)
            self._grp_visit.blockSignals(False)
            self._visit_mode = self.MODE_INSIDE
        else:
            self._grp_visit.blockSignals(True)
            self._rb_out.setChecked(True)
            self._grp_visit.blockSignals(False)
            self._visit_mode = self.MODE_OUTSIDE
        self._apply_visit_ui()
        self._refresh_visit_lbl()
        self._sync_service_tab_styles()
        self._refresh_paid_checkboxes_visibility()
        self.sync_matches_client_from_db()
        self.sync_matches_address_from_db()
        if self._zamer_id:
            self._poll.start()
            self._refresh_remote_list()

    def hide_service_checkboxes_already_enabled(self, separate_delivery_activated: bool = False) -> None:
        """Услуга уже в заказе — скрываем таб (добавляют только недостающее)."""
        if self._saved_checkbox_hide_measure:
            self._tab_buttons["measure"].setVisible(False)
        if self._saved_checkbox_hide_install:
            self._tab_buttons["install"].setVisible(False)
        if self._saved_checkbox_hide_delivery or separate_delivery_activated:
            self._tab_buttons["delivery"].setVisible(False)
        self._sync_service_tab_styles()

    def apply_measure_checkbox_order_policy(self, order_status: str) -> None:
        """После статуса «оплачен» замер через это окно не добавляют — только доставка/монтаж."""
        st = str(order_status or "").strip().lower()
        if st not in ("draft", "paid"):
            self._tab_buttons["measure"].setVisible(False)
            self._sync_service_tab_styles()

    def apply_cta_slot_visibility(self, want_measure: bool, want_install: bool, want_delivery: bool) -> None:
        """Какие услуги предлагает CTA: показать таб, если услугу ещё можно добавить."""
        self._tab_buttons["measure"].setVisible(
            (bool(want_measure) or self._service_measure) and not self._saved_checkbox_hide_measure
        )
        self._tab_buttons["install"].setVisible(
            (bool(want_install) or self._service_install) and not self._saved_checkbox_hide_install
        )
        self._tab_buttons["delivery"].setVisible(
            (bool(want_delivery) or self._service_delivery)
            and not (self._saved_checkbox_hide_delivery or False)
        )
        self._sync_service_tab_styles()

    def merge_legacy_saved_delivery(self, dblk) -> None:
        """Старые просчёты с отдельной плиткой «Доставка»: подмешать данные, не затирая уже загруженный замер."""
        if not isinstance(dblk, dict) or not dblk.get("Активирован"):
            return
        bd = dblk.get("Данные")
        if not isinstance(bd, dict):
            return
        self.chk_delivery.blockSignals(True)
        self.chk_delivery.setChecked(True)
        self.chk_delivery.blockSignals(False)
        self._service_delivery = True
        self._active_service_tab = "delivery"
        op = (bd.get("Оплата") or "").strip()
        if op in ("оплачено", "не оплачено", "не указано"):
            zd_tmp = {"Оплата доставки": op, "Оплата": op}
            self._load_payment_checkboxes_from_zd(zd_tmp)
        vd = self._visit_data if isinstance(self._visit_data, dict) else {}
        addr0 = str(vd.get("Адрес") or "").strip()
        has_km = vd.get("Расстояние до КАД") is not None
        empty_visit = (not addr0) and (not has_km) and (vd.get("Расстояние маршрута м") is None)
        if not empty_visit:
            self._refresh_visit_lbl()
            self.visitChanged.emit()
            return
        inside = bd.get("Внутри КАД")
        if inside is True or (
            inside is None
            and not bd.get("Расстояние до КАД")
            and not bd.get("Расстояние маршрута м")
        ):
            self._grp_visit.blockSignals(True)
            self._rb_in.setChecked(True)
            self._grp_visit.blockSignals(False)
            self._visit_mode = self.MODE_INSIDE
            self._visit_data = {
                "Адрес": (bd.get("Адрес") or "").strip(),
                "Внутри КАД": True,
                "Расстояние до КАД": None,
                "Расстояние маршрута м": None,
                "lat": bd.get("lat"),
                "lon": bd.get("lon"),
                "Маршрут координаты": bd.get("Маршрут координаты"),
            }
            self._addr_in.blockSignals(True)
            self._addr_in.setText(self._visit_data.get("Адрес") or "")
            self._addr_in.blockSignals(False)
        else:
            self._grp_visit.blockSignals(True)
            self._rb_out.setChecked(True)
            self._grp_visit.blockSignals(False)
            self._visit_mode = self.MODE_OUTSIDE
            self._visit_data = {
                k: bd.get(k)
                for k in (
                    "Адрес",
                    "Внутри КАД",
                    "Расстояние до КАД",
                    "Расстояние маршрута м",
                    "lat",
                    "lon",
                    "Маршрут координаты",
                )
            }
            self._visit_data["Внутри КАД"] = False
        self._apply_visit_ui()
        self._refresh_visit_lbl()
        self._sync_service_tab_styles()
        self._refresh_paid_checkboxes_visibility()
        self.visitChanged.emit()

    def _current_save_address(self) -> str:
        a = (self.edit_addr.text() or "").strip()
        return a

    @staticmethod
    def _primary_address_from_client_row(row: dict) -> str:
        if not isinstance(row, dict):
            return ""
        v = row.get("actual_address") or row.get("legal_address") or row.get("address") or ""
        return str(v).strip()

    @staticmethod
    def _format_phone_input_from_raw(ph: str) -> str:
        ph = (ph or "").strip()
        if not ph:
            return ""
        digits = "".join(ch for ch in ph if ch.isdigit())
        if len(digits) >= 10:
            d = digits[-10:]
            return "+7 (%s) %s-%s-%s" % (d[:3], d[3:6], d[6:8], d[8:10])
        return ph

    @staticmethod
    def _address_from_order_payload(payload: dict) -> str:
        if not isinstance(payload, dict):
            return ""
        zblk = payload.get("Замер")
        if isinstance(zblk, dict) and zblk.get("Активирован"):
            zd = zblk.get("Данные") if isinstance(zblk.get("Данные"), dict) else {}
            addr = (zd.get("Адрес") or "").strip()
            if addr:
                return addr
        dblk = payload.get("Доставка")
        if isinstance(dblk, dict) and dblk.get("Активирован"):
            dd = dblk.get("Данные") if isinstance(dblk.get("Данные"), dict) else {}
            addr = (dd.get("Адрес") or "").strip()
            if addr:
                return addr
        return ""

    @classmethod
    def _address_from_order_blocks_json(cls, raw_json) -> str:
        if not raw_json:
            return ""
        try:
            import json

            d = json.loads(str(raw_json))
        except Exception:
            return ""
        if not isinstance(d, dict):
            return ""
        addr = cls._address_from_order_payload(d)
        if addr:
            return addr
        ver = int(d.get("schema_version") or 1)
        products = d.get("products") if ver >= 2 else None
        if isinstance(products, list):
            for it in products:
                if not isinstance(it, dict):
                    continue
                pl = it.get("payload") if isinstance(it.get("payload"), dict) else {}
                addr = cls._address_from_order_payload(pl)
                if addr:
                    return addr
        return ""

    @classmethod
    def _resolve_client_address(cls, client_id) -> str:
        try:
            cid = int(client_id)
        except (TypeError, ValueError):
            return ""
        try:
            from db import models
        except Exception:
            return ""
        row = models.get_client_by_id(cid) or {}
        addr = cls._primary_address_from_client_row(row)
        if addr:
            return addr
        try:
            orders = models.get_orders_by_client_id(cid) or []
        except Exception:
            orders = []
        for order in orders:
            raw = order.get("blocks_calc_json")
            addr = cls._address_from_order_blocks_json(raw)
            if addr:
                return addr
        return ""

    def _fill_address_fields(self, addr: str) -> None:
        addr = (addr or "").strip()
        if not addr:
            return
        self.edit_addr.setText(addr)
        if self.has_any_service() and self._visit_mode == self.MODE_INSIDE:
            self._addr_in.setText(addr)

    def _fill_phone_from_client_row(self, row: dict) -> None:
        ph_raw = (row.get("phone") or row.get("tel") or "").strip()
        if ph_raw:
            self.phone.setText(self._format_phone_input_from_raw(ph_raw))

    def _fill_contact_from_client_row(self, row: dict) -> None:
        """Заполнить адрес и телефон из одной строки клиента (уже загруженной из БД)."""
        addr = self._primary_address_from_client_row(row)
        if addr:
            self._fill_address_fields(addr)
        self._fill_phone_from_client_row(row)

    def sync_matches_client_from_db(self) -> None:
        """Если «как у клиента» у телефона — подтянуть телефон из карточки клиента."""
        if not self.chk_match.isChecked():
            return
        pl = self._client_strip.get_payload()
        cid = pl.get("id")
        if not cid:
            return
        try:
            from db import models

            row = models.get_client_by_id(cid)
        except Exception:
            return
        if not row:
            return
        self._fill_phone_from_client_row(row)

    def sync_matches_address_from_db(self) -> None:
        """Если «как у клиента» у адреса — карточка клиента или последний заказ."""
        if not self.chk_match_addr.isChecked():
            return
        pl = self._client_strip.get_payload()
        cid = pl.get("id")
        if not cid:
            return
        addr = self._resolve_client_address(cid)
        if addr:
            self._fill_address_fields(addr)

    def _on_match_toggled(self, on: bool):
        if not on:
            return
        pl = self._client_strip.get_payload()
        cid = pl.get("id")
        if not cid:
            QMessageBox.warning(
                self,
                "Замер",
                "Не выбран клиент. Укажите клиента в строке сверху, затем снова включите «Как у клиента».",
            )
            self.chk_match.blockSignals(True)
            self.chk_match.setChecked(False)
            self.chk_match.blockSignals(False)
            return
        try:
            from db import models

            row = models.get_client_by_id(cid)
            if not row:
                return
            self._fill_phone_from_client_row(row)
        except Exception:
            pass

    def _on_match_addr_toggled(self, on: bool):
        if not on:
            return
        pl = self._client_strip.get_payload()
        cid = pl.get("id")
        if not cid:
            QMessageBox.warning(
                self,
                "Замер",
                "Не выбран клиент. Укажите клиента в строке сверху, затем снова включите «Как у клиента».",
            )
            self.chk_match_addr.blockSignals(True)
            self.chk_match_addr.setChecked(False)
            self.chk_match_addr.blockSignals(False)
            return
        addr = self._resolve_client_address(cid)
        if addr:
            self._fill_address_fields(addr)
        else:
            QMessageBox.information(
                self,
                "Адрес",
                "В карточке клиента и в его прошлых заказах адрес не найден.",
            )
            self.chk_match_addr.blockSignals(True)
            self.chk_match_addr.setChecked(False)
            self.chk_match_addr.blockSignals(False)

    def _pick_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Изображения",
            "",
            "Images (*.png *.jpg *.jpeg *.bmp *.webp *.gif)",
        )
        if not paths:
            return
        self._local_paths.extend(paths)
        self._rebuild_thumbs()
        self._upload_pending_files(list(paths))

    def _upload_pending_files(self, paths: List[str]) -> None:
        if not paths:
            return
        if not self.has_any_service():
            QMessageBox.warning(self, "Файлы", "Сначала отметьте услугу.")
            return
        ok, msg = self.validate_for_order()
        if not ok and not self._zamer_id:
            QMessageBox.warning(self, "Файлы", msg or "Заполните адрес и телефон перед загрузкой.")
            return

        class _UploadWorker(QThread):
            finished_ok = pyqtSignal(bool, str)

            def __init__(self, tile, file_paths, parent=None):
                super().__init__(parent)
                self._tile = tile
                self._paths = list(file_paths)

            def run(self):
                try:
                    self._tile._ensure_portal_card_sync()
                    zid = self._tile._zamer_id
                    if not zid:
                        self.finished_ok.emit(False, "Не удалось создать заявку на сервере.")
                        return
                    fk = _zamer_primary_file_kind(
                        self._tile._service_measure,
                        self._tile._service_install,
                        self._tile._service_delivery,
                    )
                    errs = []
                    for path in self._paths:
                        if path not in self._tile._local_paths:
                            continue
                        up = {}
                        if zamer_api_client.api_enabled():
                            up = zamer_api_client.zamer_upload_file(
                                int(zid), path, file_kind=fk, mark_complete=False
                            )
                            url = (up or {}).get("url") or (up or {}).get("file_url") or ""
                        else:
                            up = upload_sketch_file(path)
                            url = (up or {}).get("url") or ""
                        if url:
                            conn = get_raw_connection()
                            if conn:
                                try:
                                    insert_blocks_zamer_file(
                                        conn, int(zid), url, "", "manager", file_kind=fk
                                    )
                                    conn.commit()
                                except Exception as ex:
                                    conn.rollback()
                                    errs.append(str(ex))
                                finally:
                                    conn.close()
                            if path in self._tile._local_paths:
                                self._tile._local_paths.remove(path)
                        else:
                            errs.append((up or {}).get("error") or path)
                    if errs:
                        self.finished_ok.emit(False, "; ".join(str(e) for e in errs[:3]))
                    else:
                        self.finished_ok.emit(True, "")
                except Exception as ex:
                    self.finished_ok.emit(False, str(ex))

        if self._upload_thread and self._upload_thread.isRunning():
            self.lbl_upload_status.setText("загрузка…")
            return
        self.lbl_upload_status.setText("загрузка…")
        worker = _UploadWorker(self, paths, self)
        self._upload_thread = worker

        def _done(ok: bool, err: str):
            self.lbl_upload_status.setText("" if ok else "ошибка")
            if not ok and err:
                QMessageBox.warning(self, "Загрузка файлов", err)
            else:
                self.lbl_upload_status.setText("на сервере")
            self._poll.start()
            self._refresh_remote_list()
            worker.deleteLater()

        worker.finished_ok.connect(_done)
        worker.start()

    def _ensure_portal_card_sync(self) -> bool:
        """Создать/обновить blocks_zamer без диалога (для фоновой загрузки файлов)."""
        if self._zamer_id:
            return True
        addr = self._current_save_address()
        if not addr or not self.has_any_service():
            return False
        pl = self._client_strip.get_payload()
        cid = pl.get("id")
        cid_i = int(cid) if cid else None
        df = self.dt_from.date().toString("yyyy-MM-dd")
        dt = self.dt_to.date().toString("yyyy-MM-dd")
        phone = (self.phone.text() or "").replace("_", "").strip()
        extra = self.extra.toPlainText().strip()
        st_code = _zamer_service_type_code(
            bool(self._service_measure),
            bool(self._service_install),
            bool(self._service_delivery),
        )
        payload = {
            "client_id": cid_i,
            "address": addr,
            "date_from": df,
            "date_to": dt,
            "phone": phone,
            "matches_client": self.chk_match.isChecked(),
            "extra_text": extra,
            "is_measure": bool(self._service_measure),
            "is_install": bool(self._service_install),
            "is_delivery": bool(self._service_delivery),
            "service_type": st_code,
        }
        zid = None
        conn = get_raw_connection()
        if conn:
            try:
                zid = insert_blocks_zamer(
                    conn,
                    client_id=cid_i,
                    address=addr,
                    date_from=df,
                    date_to=dt,
                    phone=phone,
                    matches_client=self.chk_match.isChecked(),
                    extra_text=extra,
                    is_measure=bool(self._service_measure),
                    is_install=bool(self._service_install),
                    is_delivery=bool(self._service_delivery),
                    service_type=st_code,
                )
                if zid:
                    conn.commit()
                else:
                    conn.rollback()
            except Exception:
                conn.rollback()
                zid = None
            finally:
                conn.close()
        if zid is None and zamer_api_client.api_enabled():
            r = zamer_api_client.zamer_create(payload)
            if r and r.get("id") is not None:
                try:
                    zid = int(r["id"])
                except (TypeError, ValueError):
                    zid = None
        if zid:
            self._zamer_id = zid
            self.saved.emit()
            return True
        return False

    def _rebuild_thumbs(self):
        """Локальные превью сразу; удалённые — по одному через очередь таймеров (окно не замирает на N× сеть)."""
        self._thumb_load_gen = getattr(self, "_thumb_load_gen", 0) + 1
        gen = self._thumb_load_gen
        while self._thumb_lay.count():
            it = self._thumb_lay.takeAt(0)
            w = it.widget()
            if w:
                w.deleteLater()
        for p in self._local_paths:
            pix = QPixmap(p)
            b = QPushButton()
            b.setFixedSize(28, 28)
            if not pix.isNull():
                b.setIcon(QIcon(pix.scaled(24, 24, Qt.KeepAspectRatio, Qt.SmoothTransformation)))
            b.setStyleSheet("border:1px solid #888;")
            b.clicked.connect(lambda _=False, path=p: self._open_thumb(path))
            self._thumb_lay.addWidget(b)
        urls = list(self._remote_urls)
        has_any = bool(self._local_paths or urls)
        self._thumb_scroll.setVisible(has_any)
        if not urls:
            self._thumb_lay.addStretch(1)
            return

        def _pump(i: int):
            if gen != self._thumb_load_gen:
                return
            if i >= len(urls):
                self._thumb_lay.addStretch(1)
                return
            u = urls[i]
            b = QPushButton()
            b.setFixedSize(28, 28)
            b.setStyleSheet("border:1px solid #4a90d9;")
            b.setToolTip("загрузка…")
            b.clicked.connect(lambda _=False, url=u: self._open_thumb(url))
            self._thumb_lay.addWidget(b)

            def _load():
                if gen != self._thumb_load_gen:
                    return
                pix = QPixmap()
                raw = _download_remote_bytes(u, timeout=15)
                if raw:
                    pix.loadFromData(raw)
                if not pix.isNull():
                    b.setIcon(QIcon(pix.scaled(24, 24, Qt.KeepAspectRatio, Qt.SmoothTransformation)))
                    b.setToolTip("")
                QTimer.singleShot(0, lambda: _pump(i + 1))

            QTimer.singleShot(0, _load)

        QTimer.singleShot(0, lambda: _pump(0))

    def _open_thumb(self, src: str):
        _ThumbDialog(src, self).exec_()

    def _save_zamer(self):
        addr = self._current_save_address()
        if not addr:
            QMessageBox.warning(self, "Замер | Монтаж", "Укажите адрес.")
            return
        if not self.has_any_service():
            QMessageBox.warning(
                self, "Замер | Монтаж", "Отметьте услугу: замер, монтаж и/или доставка."
            )
            return
        pl = self._client_strip.get_payload()
        if self.chk_match.isChecked() and not pl.get("id"):
            QMessageBox.warning(
                self,
                "Замер | Монтаж",
                "Отмечено «Как у клиента», но клиент не выбран. Выберите клиента в строке сверху.",
            )
            return
        cid = pl.get("id")
        cid_i = int(cid) if cid else None
        df = self.dt_from.date().toString("yyyy-MM-dd")
        dt = self.dt_to.date().toString("yyyy-MM-dd")
        phone = (self.phone.text() or "").replace("_", "").strip()
        extra = self.extra.toPlainText().strip()
        st_code = _zamer_service_type_code(
            bool(self._service_measure),
            bool(self._service_install),
            bool(self._service_delivery),
        )
        file_kind = _zamer_primary_file_kind(
            bool(self._service_measure),
            bool(self._service_install),
            bool(self._service_delivery),
        )
        payload = {
            "client_id": cid_i,
            "address": addr,
            "date_from": df,
            "date_to": dt,
            "phone": phone,
            "matches_client": self.chk_match.isChecked(),
            "extra_text": extra,
            "is_measure": bool(self._service_measure),
            "is_install": bool(self._service_install),
            "is_delivery": bool(self._service_delivery),
            "service_type": st_code,
        }
        zid = None
        used_pg = False
        conn = get_raw_connection()
        if conn:
            try:
                zid = insert_blocks_zamer(
                    conn,
                    client_id=cid_i,
                    address=addr,
                    date_from=df,
                    date_to=dt,
                    phone=phone,
                    matches_client=self.chk_match.isChecked(),
                    extra_text=extra,
                    is_measure=bool(self._service_measure),
                    is_install=bool(self._service_install),
                    is_delivery=bool(self._service_delivery),
                    service_type=st_code,
                )
                if zid is None:
                    conn.rollback()
                else:
                    for path in self._local_paths:
                        up = {}
                        if zamer_api_client.api_enabled():
                            up = zamer_api_client.zamer_upload_file(
                                int(zid), path, file_kind=file_kind, mark_complete=False
                            )
                            url = (up or {}).get("url") or (up or {}).get("file_url") or ""
                        else:
                            up = upload_sketch_file(path)
                            url = (up or {}).get("url") or ""
                        if url:
                            insert_blocks_zamer_file(
                                conn, zid, url, "", "desktop", file_kind=file_kind
                            )
                    conn.commit()
                    used_pg = True
            except Exception as e:
                conn.rollback()
                QMessageBox.critical(self, "Замер | Монтаж", str(e))
                zid = None
            finally:
                conn.close()

        if zid is None and zamer_api_client.api_enabled():
            r = zamer_api_client.zamer_create(payload)
            if r and r.get("id") is not None:
                try:
                    zid = int(r["id"])
                except (TypeError, ValueError):
                    zid = None

        if zid is None:
            QMessageBox.warning(
                self,
                "Замер | Монтаж",
                "Не удалось сохранить заявку (нет связи с PostgreSQL или API). "
                "Проверьте MC_PG_* / config и секцию [zamer_api] в app.cfg (или MC_ZAMER_*).",
            )
            return

        if not used_pg and self._local_paths and zamer_api_client.api_enabled():
            for path in self._local_paths:
                up = zamer_api_client.zamer_upload_file(
                    zid, path, file_kind=file_kind, mark_complete=False
                )
                url = (up or {}).get("url") or ""
                if not url and not (up or {}).get("ok"):
                    QMessageBox.warning(
                        self,
                        "Замер | Монтаж",
                        "Файл: %s" % ((up or {}).get("error") or "ошибка загрузки"),
                    )
        self._zamer_id = zid
        self._local_paths.clear()
        self._poll.start()
        self.saved.emit()
        QMessageBox.information(self, "Замер | Монтаж", "Сохранено, № %s" % zid)
        self._refresh_remote_list()

    def _refresh_remote_list(self):
        if not self._zamer_id:
            self._remote_urls.clear()
            self._rebuild_thumbs()
            return
        urls: List[str] = []
        if zamer_api_client.api_enabled():
            for row in zamer_api_client.zamer_list_local_files_from_api(self._zamer_id):
                u = row.get("file_url") or row.get("url") or ""
                if u:
                    urls.append(_resolved_remote_url(u))
        else:
            conn = get_raw_connection()
            if conn:
                try:
                    for row in fetch_blocks_zamer_files(conn, self._zamer_id):
                        u = (row.get("file_url") or "").strip()
                        if u:
                            urls.append(_resolved_remote_url(u))
                finally:
                    conn.close()
        self._remote_urls = urls
        self._rebuild_thumbs()

    def _poll_files(self):
        if self._zamer_id:
            self._refresh_remote_list()

    def _download_all(self):
        if not self._remote_urls:
            QMessageBox.information(self, "Замер | Монтаж", "Нет файлов для скачивания.")
            return
        d = QFileDialog.getExistingDirectory(self, "Папка для файлов")
        if not d:
            return
        for i, u in enumerate(self._remote_urls):
            data = _download_remote_bytes(u, timeout=60)
            if not data:
                QMessageBox.warning(self, "Замер | Монтаж", "Ошибка загрузки: %s" % (u or "файл"))
                return
            name = "zamer_%s_%s" % (i, os.path.basename(u.split("?")[0]) or "file.bin")
            path = os.path.join(d, name)
            with open(path, "wb") as f:
                f.write(data)
        QMessageBox.information(self, "Замер | Монтаж", "Файлы сохранены.")

    def reset_to_defaults(self) -> None:
        self._poll.stop()
        self._zamer_id = None
        self._local_paths.clear()
        self._remote_urls.clear()
        self.edit_addr.clear()
        self._addr_in.clear()
        self.phone.clear()
        self.extra.clear()
        self._oplata.blockSignals(True)
        self._oplata.setCurrentIndex(0)
        self._oplata.blockSignals(False)
        self.chk_match.setChecked(False)
        self.chk_match_addr.setChecked(False)
        self.chk_paid_measure.setChecked(False)
        self.chk_paid_delivery.setChecked(False)
        self.chk_paid_install.setChecked(False)
        self._active_service_tab = "measure"
        self.chk_measure.blockSignals(True)
        self.chk_install.blockSignals(True)
        self.chk_delivery.blockSignals(True)
        self.chk_measure.setChecked(False)
        self.chk_install.setChecked(False)
        self.chk_delivery.setChecked(False)
        self.chk_measure.blockSignals(False)
        self.chk_install.blockSignals(False)
        self.chk_delivery.blockSignals(False)
        self._service_measure = False
        self._service_install = False
        self._service_delivery = False
        self._saved_checkbox_hide_measure = False
        self._saved_checkbox_hide_install = False
        self._saved_checkbox_hide_delivery = False
        self._grp_visit.blockSignals(True)
        self._rb_in.setChecked(True)
        self._grp_visit.blockSignals(False)
        self._visit_mode = self.MODE_INSIDE
        self._visit_data = {}
        self._price_rub = None
        self._price_lines = []
        self._edit_montage_price.blockSignals(True)
        self._edit_montage_price.clear()
        self._edit_montage_price.blockSignals(False)
        self._montage_price_manual = None
        self._sync_montage_price_visibility()
        if hasattr(self, "lbl_upload_status"):
            self.lbl_upload_status.setText("")
        self._apply_visit_ui()
        self._refresh_visit_lbl()
        self._sync_service_tab_styles()
        self._refresh_paid_checkboxes_visibility()
        self._rebuild_thumbs()

    def has_saved_zamer(self) -> bool:
        return self._zamer_id is not None

    def highlight_zamer_used(self) -> bool:
        if self.has_saved_zamer():
            return True
        if self.has_any_service() and self.is_configured_for_visit_price():
            return True
        return False
