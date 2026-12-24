# -*- coding: utf-8 -*-
"""Загрузка app.cfg (INI). Путь к файлу — рядом с run.py или корень MAIN_PROJECT."""
import os
import sys

try:
    from configparser import ConfigParser
except ImportError:
    from ConfigParser import ConfigParser


def _frozen_install_root():
    if not getattr(sys, 'frozen', False):
        return None
    return os.path.dirname(os.path.abspath(sys.executable))


def _main_project_has_cfg(mp):
    return bool(mp) and os.path.isfile(os.path.join(mp, 'app.cfg'))


def _frozen_main_project_candidates():
    """Полный MAIN_PROJECT важнее частичной папки дельты рядом с exe."""
    out = []
    ed = _frozen_install_root()
    if ed:
        out.append(os.path.join(ed, 'MAIN_PROJECT'))
    meipass = getattr(sys, '_MEIPASS', None)
    if meipass:
        out.append(os.path.join(os.path.abspath(meipass), 'MAIN_PROJECT'))
    if ed:
        out.append(os.path.join(ed, '_internal', 'MAIN_PROJECT'))
    seen = set()
    uniq = []
    for mp in out:
        key = os.path.normcase(os.path.abspath(mp))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(mp)
    return uniq


def _frozen_bundle_root():
    """Корень дерева приложения: полный MAIN_PROJECT, затем _MEIPASS."""
    if not getattr(sys, 'frozen', False):
        return None
    for mp in _frozen_main_project_candidates():
        if _main_project_has_cfg(mp):
            return os.path.dirname(os.path.abspath(mp))
    meipass = getattr(sys, '_MEIPASS', None)
    if meipass and os.path.isdir(os.path.join(meipass, 'MAIN_PROJECT')):
        return os.path.abspath(meipass)
    ed = _frozen_install_root()
    if ed and os.path.isdir(os.path.join(ed, '_internal', 'MAIN_PROJECT')):
        return os.path.join(ed, '_internal')
    return ed


def get_base_dir():
    """Корень MAIN_PROJECT (папка, где run.py и app.cfg)."""
    if getattr(sys, 'frozen', False):
        for mp in _frozen_main_project_candidates():
            if _main_project_has_cfg(mp):
                return mp
        br = _frozen_bundle_root()
        if br and os.path.isdir(os.path.join(br, 'MAIN_PROJECT')):
            return os.path.join(br, 'MAIN_PROJECT')
        ed = _frozen_install_root() or os.path.dirname(os.path.abspath(sys.executable))
        internal_mp = os.path.join(ed, '_internal', 'MAIN_PROJECT')
        if os.path.isdir(internal_mp):
            return internal_mp
        return os.path.join(ed, 'MAIN_PROJECT')
    return os.path.dirname(os.path.abspath(__file__))


def get_mirror_cut_root():
    """Корень дерева с раскроем: каталог, где есть app_state.py, ui/, logic/ (не всегда прямой родитель MAIN_PROJECT)."""
    if getattr(sys, 'frozen', False):
        br = _frozen_bundle_root()
        if br:
            return br
        ed = _frozen_install_root()
        if ed and os.path.isdir(os.path.join(ed, '_internal', 'db')):
            return os.path.join(ed, '_internal')
    mp = os.path.normpath(os.path.abspath(get_base_dir()))
    p = mp
    for _ in range(12):
        parent = os.path.dirname(p)
        if parent == p:
            break
        if os.path.isfile(os.path.join(parent, 'app_state.py')):
            return parent
        p = parent
    return os.path.dirname(mp)


def _cfg_search_paths():
    paths = [os.path.join(get_base_dir(), 'app.cfg')]
    if getattr(sys, 'frozen', False):
        for mp in _frozen_main_project_candidates():
            paths.append(os.path.join(mp, 'app.cfg'))
    seen = set()
    out = []
    for path in paths:
        key = os.path.normcase(os.path.abspath(path))
        if key in seen:
            continue
        seen.add(key)
        out.append(path)
    return out


def load_cfg():
    """Загрузить app.cfg. Возвращает ConfigParser или None если файла нет."""
    path = None
    for candidate in _cfg_search_paths():
        if os.path.isfile(candidate):
            path = candidate
            break
    if not path:
        return None
    cfg = ConfigParser()
    try:
        with open(path, 'r', encoding='utf-8') as f:
            cfg.read_file(f)
    except Exception:
        return None
    return cfg


def get_cfg_string(cfg, section, key, default=''):
    if not cfg or not cfg.has_section(section) or not cfg.has_option(section, key):
        return default
    return cfg.get(section, key).strip()


def get_cfg_int(cfg, section, key, default=0):
    try:
        return cfg.getint(section, key) if cfg and cfg.has_section(section) and cfg.has_option(section, key) else default
    except Exception:
        return default


# Глобальный загруженный конфиг (заполняется в run.py при старте)
_app_cfg = None


def set_app_cfg(cfg):
    global _app_cfg
    _app_cfg = cfg


def app_cfg():
    return _app_cfg


_COLOR_DEFAULTS = {
    'main_window_bg': '#E8F4FC',
    'orders_area_bg': '#D4EBF7',
    'header_bg': '#B8DAF0',
    'header_text': '#1a365d',
    'button_bg': '#4682B4',
    'button_text': '#FFFFFF',
    'button_hover': '#5A9BD5',
    'role_admin': '#C41E3A',
    'role_managing': '#228B22',
    'role_manager': '#1E90FF',
    'order_tile_bg': '#FFFFFF',
    'order_tile_bg_alt': '#E8F4FC',
    'order_tile_border': '#5A9BD5',
    'order_tile_completed_bg': '#E0F2E9',
    'order_tile_completed_bg_alt': '#C8E6D4',
    'order_tile_completed_border': '#2E8B57',
    'status_draft': '#B0B0B0',
    'status_paid': '#4A90E2',
    'status_in_progress': '#9B59B6',
    'status_made': '#B4DAC7',
    'status_checked_qr': '#F6A316',
    'status_shipped': '#EC6227',
    'status_completed': '#3A7C1E',
    'login_bg': '#E8F4FC',
    'login_button': '#4682B4',
}


def color(section_key):
    """Вернуть HEX цвет из [colors]: section_key например 'main_window_bg'."""
    fallback = _COLOR_DEFAULTS.get(section_key, '#E8F4FC')
    c = app_cfg()
    if not c or not c.has_section('colors') or not c.has_option('colors', section_key):
        return fallback
    return c.get('colors', section_key).strip() or fallback


def tile_font_size():
    """Размер шрифта в плитках заказов из [ui] tile_font_size (по умолчанию 8)."""
    return get_cfg_int(app_cfg(), 'ui', 'tile_font_size', 8)


def tile_max_height():
    """Максимальная высота плитки в пикселях из [ui] tile_max_height (по умолчанию 95)."""
    return get_cfg_int(app_cfg(), 'ui', 'tile_max_height', 95)
