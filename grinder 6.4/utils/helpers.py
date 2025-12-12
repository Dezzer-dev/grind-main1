"""Helper utility functions"""
import os
import logging
from ctypes import windll, byref, c_int

logger = logging.getLogger(__name__)


def enable_dark_title_bar(tk_window):
    """Enable dark title bar for Windows applications"""
    if os.name != 'nt':
        return
    try:
        hwnd = tk_window.winfo_id()
        use_dark = c_int(1)
        # 20 — Windows 10 2004+/11, 19 — Windows 10 1809+
        for attr in (20, 19):
            windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, byref(use_dark), 4)
    except Exception as e:
        logger.error(f"Failed to enable dark title bar: {e}")

