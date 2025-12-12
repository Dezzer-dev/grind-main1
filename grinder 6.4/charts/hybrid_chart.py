import websocket
import json
import threading
import time
import matplotlib.pyplot as plt
import matplotlib.animation as animation
import matplotlib.dates as mdates
from datetime import datetime
import numpy as np
import logging
import requests
from bs4 import BeautifulSoup
import re
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
import os
import queue
import pyperclip
import math
from concurrent.futures import ThreadPoolExecutor
# Не используем deque - обычные списки быстрее для наших операций

logger = logging.getLogger(__name__)


class HybridChart:
    def __init__(self, parent_window=None, exchange_visibility=None, parent_gui=None):
        # Данные для графика (храним как списки; для оси X дублируем числа matplotlib)
        self.times = []              # datetime объектов для вспомогательных действий
        self.time_nums = []          # значения matplotlib date (float) для быстрого рендера
        self.mexc_prices = []
        self.binance_prices = []
        self.bybit_prices = []
        self.okx_prices = []
        self.bitget_prices = []
        self.gate_prices = []
        self.bingx_prices = []
        self.dex_prices = []

        # Ограничение числа точек и выборка для пересчёта осей
        self.max_points = 900
        self.axis_sample_size = 300
        self.x_window_minutes = 1.0
        self.animation_interval = 30
        self.immediate_render_min_interval = 0.01  # секунды между мгновенными отрисовками (уменьшено с 0.04 для более быстрого обновления)
        self._last_immediate_render = 0.0
        self._immediate_render_scheduled = False
        self._immediate_render_in_progress = False
        self._manual_frame_counter = 0
        self._immediate_render_mode = False
        self._full_refresh_pending = False
        self._window_drag_active = False
        self._window_drag_timer = None
        self._pending_data_points = 0
        
        # Реальные данные
        self.mexc_price = None
        self.binance_price = None
        self.bybit_price = None
        self.okx_price = None
        self.bitget_price = None
        self.gate_price = None
        self.bingx_price = None
        self.dex_price = None

        # Отслеживание обновлений данных
        self._all_exchange_keys = ['mexc', 'binance', 'bybit', 'okx', 'bitget', 'gate', 'bingx', 'dex']
        self._last_known_prices = {key: None for key in self._all_exchange_keys}
        self._changed_exchanges = set()
        self._exchange_last_update = {key: 0.0 for key in self._all_exchange_keys}
        self.exchange_stale_timeout = 20.0
        self._bingx_watchdog_running = False
        self._bingx_reconnect_lock = threading.Lock()
        self._bingx_restart_pending = False
        self._bingx_restart_timer = None

        self._bitget_watchdog_running = False
        self._bitget_reconnect_lock = threading.Lock()
        self._bitget_restart_pending = False
        self._bitget_restart_timer = None
        self.data_dirty = False
        self._data_lock = threading.RLock()
        
        # Настройки видимости бирж
        if exchange_visibility is None:
            exchange_visibility = {
                'mexc': True,
                'binance': True,
                'bybit': True,
                'okx': True,
                'bitget': True,
                'gate': True,
                'bingx': True,
                'dex': True
            }
        self.exchange_visibility = exchange_visibility
        
        # WebSocket соединения
        self.ws_mexc = None
        self.ws_binance = None
        self.ws_bybit = None
        self.ws_okx = None
        self.ws_bitget = None
        self.ws_gate = None
        self.ws_bingx = None
        
        # Флаги для отслеживания подключений
        self.running = True
        self.binance_connected = False
        self.bybit_connected = False
        self.okx_connected = False
        self.bitget_connected = False
        self.gate_connected = False
        self.bingx_connected = False
        
        # Родительское окно и GUI
        self.parent_window = parent_window
        self.parent_gui = parent_gui
        
        # Настройка matplotlib
        plt.style.use('dark_background')
        self.fig, self.ax = plt.subplots(figsize=(6, 4))
        # Тёмный фон для фигуры и области графика
        self.fig.patch.set_facecolor('#000000')
        self.ax.set_facecolor('#000000')
        
        # Включаем интерактивные возможности
        self.fig.canvas.mpl_connect('scroll_event', self.on_scroll)
        self.fig.canvas.mpl_connect('button_press_event', self.on_press)
        self.fig.canvas.mpl_connect('button_release_event', self.on_release)
        self.fig.canvas.mpl_connect('motion_notify_event', self.on_motion)
        self.fig.canvas.mpl_connect('button_press_event', self.on_click)
        self.fig.canvas.mpl_connect('key_press_event', self.on_key_press)
        
        # Переменные для отслеживания двойного клика
        self.last_click_time = 0
        self.double_click_threshold = 0.3  # 300мс для двойного клика
        self.spread_chart_window = None  # Окно графика спредов
        
        # Переменные для панорамирования
        self.pan_start = None
        self.pan_active = False
        
        # Флаг для отключения автоматического масштабирования
        self.manual_zoom = False
        self.manual_xlim = None
        self.manual_ylim = None
        
        # Настройка графика (заголовок будет обновлен в start)
        self.ax.set_title('Loading...', color='white', fontsize=16, fontweight='bold')
        self.ax.set_xlabel('Time', color='white', fontsize=12)
        self.ax.set_ylabel('Price', color='white', fontsize=12)
        self.ax.tick_params(colors='white', labelsize=10)
        # Разместить цену (ось Y) справа
        self.ax.yaxis.tick_right()
        self.ax.yaxis.set_label_position('right')
        self.ax.spines['right'].set_color('white')
        self.ax.spines['left'].set_visible(False)
        self.ax.spines['top'].set_visible(False)
        self.ax.spines['bottom'].set_color('white')
        self.ax.grid(True, alpha=0.2, linestyle='-', linewidth=0.5)
        
        # Настройка отступов графика (убираем левый отступ, добавляем правый для меток)
        self.fig.subplots_adjust(left=0.02, right=0.85, top=0.85, bottom=0.1)
        
        # Инициализация линий с более контрастными цветами
        self.line_mexc, = self.ax.plot([], [], color='#00FF00', linewidth=3, label='MEXC Price', alpha=0.9)
        self.line_binance, = self.ax.plot([], [], color='#FFD700', linewidth=3, label='Binance Futures Price', alpha=0.9)
        self.line_bybit, = self.ax.plot([], [], color='#0080FF', linewidth=3, label='Bybit Price', alpha=0.9)
        self.line_okx, = self.ax.plot([], [], color='#FFFFFF', linewidth=3, label='OKX Futures Price', alpha=0.9)
        self.line_bitget, = self.ax.plot([], [], color='#40E0D0', linewidth=3, label='Bitget Price', alpha=0.9)
        self.line_gate, = self.ax.plot([], [], color='#FF7F50', linewidth=2, label='Gate Price', alpha=0.9)
        self.line_bingx, = self.ax.plot([], [], color='#FF00FF', linewidth=2, label='BingX Price', alpha=0.9)
        self.line_dex, = self.ax.plot([], [], color='#FF0000', linewidth=3, label='DEX Price (OKX)', alpha=0.9)
        
        # Fill between для каждой биржи (как в старой версии)
        self.fill_enabled = False  # По умолчанию выключено для производительности
        self.fill_mexc = None
        self.fill_binance = None
        self.fill_bybit = None
        self.fill_okx = None
        self.fill_bitget = None
        self.fill_gate = None
        self.fill_bingx = None
        self.fill_dex = None
        
        # Легенда удалена - не нужна, так как цвета и так видны
        # legend = self.ax.legend(...)
        
        # Текст для спреда удален - теперь используется только табличка
        
        # Словарь цветов для каждой биржи
        self.exchange_colors = {
            'MEXC': '#00FF00',      # Зеленый
            'BINANCE': '#FFD700',   # Золотой
            'BYBIT': '#0080FF',     # Синий
            'OKX': '#FFFFFF',       # Белый
            'BITGET': '#40E0D0',    # Бирюзовый
            'GATE': '#FF7F50',      # Коралл
            'BINGX': '#FF00FF',     # Фиолетовый
            'DEX': '#FF0000'        # Красный
        }
        
        # Табличка со спредами в НИЖНЕМ левом углу (с кликабельностью для открытия графика)
        # Создаем список текстовых элементов для каждой пары
        # Для каждой пары нужно два элемента: первая биржа и остальное (вторая биржа + значение)
        self.spread_table_texts = []
        self.spread_table_vertical_spacing = 0.04  # Базовый вертикальный отступ
        self.spread_table_base_v_spacing = 0.04  # Для ползунка
        self.spread_table_h_offset_multiplier = 8.5  # Множитель для горизонтального отступа
        base_fontsize = 9
        
        for i in range(15):  # Максимум 15 пар спредов
            # Первая биржа (будет своим цветом)
            text_elem1 = self.ax.text(
                0.02, 0.02 + (i * self.spread_table_vertical_spacing), '', transform=self.ax.transAxes,
                va='bottom', ha='left', color='white', fontsize=base_fontsize, fontweight='bold',
                family='monospace', clip_on=False, zorder=20
            )
            text_elem1.set_visible(False)
            
            # Остальное: дефис + вторая биржа + значение (будет цветом второй биржи)
            text_elem2 = self.ax.text(
                0.02, 0.02 + (i * self.spread_table_vertical_spacing), '', transform=self.ax.transAxes,
                va='bottom', ha='left', color='white', fontsize=base_fontsize, fontweight='bold',
                family='monospace', clip_on=False, zorder=20
            )
            text_elem2.set_visible(False)
            
            self.spread_table_texts.append((text_elem1, text_elem2))
        
        # Переменная для заливки (отключена)
        self.fill_cex = None

        # Метки цен на правой оси для CEX и DEX
        self.cex_price_label = self.ax.text(
            1.01, 0, '', transform=self.ax.get_yaxis_transform(), va='center', ha='left',
            color='white', fontsize=12, fontweight='bold', clip_on=False, zorder=15,
            bbox=dict(boxstyle='round,pad=0.3', facecolor='#154c1d', alpha=0.9, edgecolor='white', linewidth=1)
        )
        self.binance_price_label = self.ax.text(
            1.01, 0, '', transform=self.ax.get_yaxis_transform(), va='center', ha='left',
            color='white', fontsize=12, fontweight='bold', clip_on=False, zorder=15,
            bbox=dict(boxstyle='round,pad=0.3', facecolor='#8B6914', alpha=0.9, edgecolor='white', linewidth=1)
        )
        self.bybit_price_label = self.ax.text(
            1.01, 0, '', transform=self.ax.get_yaxis_transform(), va='center', ha='left',
            color='white', fontsize=12, fontweight='bold', clip_on=False, zorder=15,
            bbox=dict(boxstyle='round,pad=0.3', facecolor='#1a3d66', alpha=0.9, edgecolor='white', linewidth=1)
        )
        self.okx_price_label = self.ax.text(
            1.01, 0, '', transform=self.ax.get_yaxis_transform(), va='center', ha='left',
            color='black', fontsize=12, fontweight='bold', clip_on=False, zorder=15,
            bbox=dict(boxstyle='round,pad=0.3', facecolor='#FFFFFF', alpha=0.9, edgecolor='white', linewidth=1)
        )
        self.bitget_price_label = self.ax.text(
            1.01, 0, '', transform=self.ax.get_yaxis_transform(), va='center', ha='left',
            color='white', fontsize=12, fontweight='bold', clip_on=False, zorder=15,
            bbox=dict(boxstyle='round,pad=0.3', facecolor='#40E0D0', alpha=0.9, edgecolor='white', linewidth=1)
        )
        self.gate_price_label = self.ax.text(
            1.01, 0, '', transform=self.ax.get_yaxis_transform(), va='center', ha='left',
            color='white', fontsize=12, fontweight='bold', clip_on=False, zorder=15,
            bbox=dict(boxstyle='round,pad=0.3', facecolor='#CD5C5C', alpha=0.9, edgecolor='white', linewidth=1)
        )
        self.bingx_price_label = self.ax.text(
            1.01, 0, '', transform=self.ax.get_yaxis_transform(), va='center', ha='left',
            color='white', fontsize=12, fontweight='bold', clip_on=False, zorder=15,
            bbox=dict(boxstyle='round,pad=0.3', facecolor='#8B008B', alpha=0.9, edgecolor='white', linewidth=1)
        )
        self.dex_price_label = self.ax.text(
            1.01, 0, '', transform=self.ax.get_yaxis_transform(), va='center', ha='left',
            color='white', fontsize=12, fontweight='bold', clip_on=False, zorder=15,
            bbox=dict(boxstyle='round,pad=0.3', facecolor='#6b1f1f', alpha=0.9, edgecolor='white', linewidth=1)
        )

        # Горизонтальные направляющие линии под метки
        self.cex_guide = self.ax.axhline(y=np.nan, color='#00FF00', linestyle='--', alpha=0.5, linewidth=2, zorder=3)
        self.binance_guide = self.ax.axhline(y=np.nan, color='#FFD700', linestyle='--', alpha=0.5, linewidth=2, zorder=3)
        self.bybit_guide = self.ax.axhline(y=np.nan, color='#0080FF', linestyle='--', alpha=0.5, linewidth=2, zorder=3)
        self.okx_guide = self.ax.axhline(y=np.nan, color='#FFFFFF', linestyle='--', alpha=0.5, linewidth=2, zorder=3)
        self.bitget_guide = self.ax.axhline(y=np.nan, color='#40E0D0', linestyle='--', alpha=0.5, linewidth=2, zorder=3)
        self.gate_guide = self.ax.axhline(y=np.nan, color='#FF7F50', linestyle='--', alpha=0.5, linewidth=2, zorder=3)
        self.bingx_guide = self.ax.axhline(y=np.nan, color='#FF00FF', linestyle='--', alpha=0.5, linewidth=2, zorder=3)
        self.dex_guide = self.ax.axhline(y=np.nan, color='#FF0000', linestyle='--', alpha=0.5, linewidth=2, zorder=3)

        # Маркеры отключены
        self.cex_marker = None
        self.dex_marker = None

        # Бейджи прямо у правой границы оси (дублируют текст и фиксируются к правому краю)
        # Используем размер по умолчанию badge_width = 0.11
        default_pad = 0.11 * 0.5  # pad_size = width * 0.5
        default_font = 0.11 * 60  # font_size = width * 60
        self.cex_badge = self.ax.annotate('', xy=(0, 0), xytext=(8, 0), textcoords='offset points',
                                          ha='left', va='center', color='white', fontweight='bold', zorder=16, clip_on=False,
                                          fontsize=default_font,
                                          bbox=dict(boxstyle=f'round,pad={default_pad}', fc='#1e7f2e', ec='white', linewidth=1, alpha=0.95))
        self.binance_badge = self.ax.annotate('', xy=(0, 0), xytext=(8, 0), textcoords='offset points',
                                          ha='left', va='center', color='white', fontweight='bold', zorder=16, clip_on=False,
                                          fontsize=default_font,
                                          bbox=dict(boxstyle=f'round,pad={default_pad}', fc='#B8860B', ec='white', linewidth=1, alpha=0.95))
        self.bybit_badge = self.ax.annotate('', xy=(0, 0), xytext=(8, 0), textcoords='offset points',
                                          ha='left', va='center', color='white', fontweight='bold', zorder=16, clip_on=False,
                                          fontsize=default_font,
                                          bbox=dict(boxstyle=f'round,pad={default_pad}', fc='#1a3d66', ec='white', linewidth=1, alpha=0.95))
        self.okx_badge = self.ax.annotate('', xy=(0, 0), xytext=(8, 0), textcoords='offset points',
                                          ha='left', va='center', color='black', fontweight='bold', zorder=16, clip_on=False,
                                          fontsize=default_font,
                                          bbox=dict(boxstyle=f'round,pad={default_pad}', fc='#FFFFFF', ec='white', linewidth=1, alpha=0.95))
        self.bitget_badge = self.ax.annotate('', xy=(0, 0), xytext=(8, 0), textcoords='offset points',
                                          ha='left', va='center', color='white', fontweight='bold', zorder=16, clip_on=False,
                                          fontsize=default_font,
                                          bbox=dict(boxstyle=f'round,pad={default_pad}', fc='#40E0D0', ec='white', linewidth=1, alpha=0.95))
        self.gate_badge = self.ax.annotate('', xy=(0, 0), xytext=(8, 0), textcoords='offset points',
                                          ha='left', va='center', color='white', fontweight='bold', zorder=16, clip_on=False,
                                          fontsize=default_font,
                                          bbox=dict(boxstyle=f'round,pad={default_pad}', fc='#CD5C5C', ec='white', linewidth=1, alpha=0.95))
        self.bingx_badge = self.ax.annotate('', xy=(0, 0), xytext=(8, 0), textcoords='offset points',
                                          ha='left', va='center', color='white', fontweight='bold', zorder=16, clip_on=False,
                                          fontsize=default_font,
                                          bbox=dict(boxstyle=f'round,pad={default_pad}', fc='#8B008B', ec='white', linewidth=1, alpha=0.95))
        self.dex_badge = self.ax.annotate('', xy=(0, 0), xytext=(8, 0), textcoords='offset points',
                                          ha='left', va='center', color='white', fontweight='bold', zorder=16, clip_on=False,
                                          fontsize=default_font,
                                          bbox=dict(boxstyle=f'round,pad={default_pad}', fc='#9e2e2e', ec='white', linewidth=1, alpha=0.95))
        
        # Исполнители
        self.spread_executor = ThreadPoolExecutor(max_workers=1)
        self._spread_compute_in_progress = False
        self._spread_recompute_needed = False
        self._spread_pending_result = None
        self._deferred_spread_result = None
        self._spread_latest_values = None
        self._spread_request_id = 0

        # Привязки окна
        self._configure_binding = None
        self._destroy_binding = None

        if self.parent_window is not None:
            self._setup_window_hooks()

        logger.info("Hybrid chart initialized")

    def _setup_window_hooks(self):
        try:
            self._configure_binding = self.parent_window.bind('<Configure>', self._on_window_configure, add='+')
            self._destroy_binding = self.parent_window.bind('<Destroy>', self._on_window_destroy, add='+')
        except Exception as exc:
            logger.debug(f"Failed to bind window events: {exc}")

    def _on_window_destroy(self, *_):
        self._window_drag_active = False
        if self._window_drag_timer and self.parent_window:
            try:
                self.parent_window.after_cancel(self._window_drag_timer)
            except Exception:
                pass
        self._window_drag_timer = None

    def _on_window_configure(self, *_):
        self._window_drag_active = True
        if self._window_drag_timer and self.parent_window:
            try:
                self.parent_window.after_cancel(self._window_drag_timer)
            except Exception:
                pass
        if self.parent_window:
            try:
                self._window_drag_timer = self.parent_window.after(150, self._end_window_drag)
            except Exception:
                self._window_drag_timer = None

    def _end_window_drag(self):
        self._window_drag_timer = None
        self._window_drag_active = False
        if self._full_refresh_pending or self.data_dirty:
            self._request_immediate_render()
        if self._deferred_spread_result:
            pending = self._deferred_spread_result
            self._deferred_spread_result = None
            self._apply_spread_result(pending)

    def _schedule_spread_compute(self, current_values):
        self._spread_latest_values = current_values
        if self._window_drag_active:
            return
        if self._spread_compute_in_progress:
            self._spread_recompute_needed = True
            return

        visible = {ex: bool(self.exchange_visibility.get(ex, True)) for ex in self._all_exchange_keys}
        values_copy = {ex: (float(val) if val is not None else None) for ex, val in current_values.items()}
        request_id = self._spread_request_id
        self._spread_request_id += 1
        self._spread_compute_in_progress = True
        self.spread_executor.submit(self._compute_spreads_worker, request_id, values_copy, visible)

    def _compute_spreads_worker(self, request_id, values, visible):
        entries = []
        max_spread = 0.0
        try:
            ex_order = ['mexc', 'binance', 'bybit', 'okx', 'bitget', 'gate', 'bingx', 'dex']
            for i, ex1 in enumerate(ex_order):
                if not visible.get(ex1, True):
                    continue
                p1 = values.get(ex1)
                if p1 is None or p1 <= 0:
                    continue
                for j in range(i + 1, len(ex_order)):
                    ex2 = ex_order[j]
                    if not visible.get(ex2, True):
                        continue
                    p2 = values.get(ex2)
                    if p2 is None or p2 <= 0:
                        continue
                    spread = ((p2 - p1) / p1) * 100
                    entries.append((ex1, ex2, spread))
                    abs_spread = abs(spread)
                    if abs_spread > max_spread:
                        max_spread = abs_spread
        except Exception as exc:
            logger.error(f"Spread compute error: {exc}")
            entries = []
            max_spread = 0.0

        self._deliver_spread_result(request_id, entries, max_spread)

    def _deliver_spread_result(self, request_id, entries, max_spread):
        def callback():
            self._spread_pending_result = {
                'entries': entries,
                'max_spread': max_spread,
                'request_id': request_id
            }
            self._spread_compute_in_progress = False
            if self._spread_recompute_needed:
                self._spread_recompute_needed = False
                if self._spread_latest_values:
                    self._schedule_spread_compute(self._spread_latest_values)

        try:
            if self.parent_window is not None:
                self.parent_window.after_idle(callback)
            else:
                canvas = getattr(self.fig, "canvas", None)
                if canvas is not None:
                    timer = canvas.new_timer(interval=0)
                    timer.single_shot = True
                    timer.add_callback(callback)
                    timer.start()
                else:
                    callback()
        except Exception:
            callback()

    def _apply_spread_result(self, result):
        if self._window_drag_active:
            # Переносим обновление спредов до завершения перетаскивания окна
            self._deferred_spread_result = result
            return

        entries = result.get('entries') or []
        max_spread = result.get('max_spread', 0.0)

        if entries:
            self.current_spread = max_spread
            for i, (ex1, ex2, spread) in enumerate(entries[:15]):
                ex1_upper = ex1.upper()
                ex2_upper = ex2.upper()
                color1 = self.exchange_colors.get(ex1_upper, '#FFFFFF')
                color2 = self.exchange_colors.get(ex2_upper, '#FFFFFF')
                y_position = 0.02 + (i * self.spread_table_vertical_spacing)

                text_elem1, text_elem2 = self.spread_table_texts[i]
                text_elem1.set_text(ex1_upper)
                text_elem1.set_color(color1)
                text_elem1.set_position((0.02, y_position))
                text_elem1.set_visible(True)

                char_width = 0.0095
                x_offset = 0.02 + (self.spread_table_h_offset_multiplier * char_width)
                text_elem2.set_position((x_offset, y_position))
                text_elem2.set_text(f"-{ex2_upper}: {spread:+.2f}%")
                text_elem2.set_color(color2)
                text_elem2.set_visible(True)

            for j in range(len(entries[:15]), len(self.spread_table_texts)):
                text_elem1, text_elem2 = self.spread_table_texts[j]
                text_elem1.set_visible(False)
                text_elem2.set_visible(False)
        else:
            for text_elem1, text_elem2 in self.spread_table_texts:
                text_elem1.set_visible(False)
                text_elem2.set_visible(False)
            self.current_spread = 0

    def _register_price_update(self, exchange, price):
        """Фиксирует обновление цены и помечает график для перерисовки."""
        if exchange not in self._all_exchange_keys:
            return
        
        # Игнорируем обновления от невидимых бирж
        if not self.exchange_visibility.get(exchange, True):
            return

        try:
            numeric_price = float(price)
        except (TypeError, ValueError):
            return

        prev = self._last_known_prices.get(exchange)

        changed = False
        if prev is None:
            changed = True
        else:
            try:
                if np.isnan(prev) or np.isnan(numeric_price):
                    changed = True
                else:
                    changed = abs(prev - numeric_price) > 1e-9
            except TypeError:
                changed = True

        self._last_known_prices[exchange] = numeric_price
        self._exchange_last_update[exchange] = time.time()

        if changed:
            self._changed_exchanges.add(exchange)
            self.data_dirty = True
            try:
                self._append_current_prices()
            except Exception:
                pass
            self._request_immediate_render()

    def _consume_changed_exchanges(self):
        changed = set(self._changed_exchanges)
        self._changed_exchanges.clear()
        return changed

    def _request_immediate_render(self):
        """Планирует мгновенную перерисовку графика в главном потоке."""
        if self._window_drag_active:
            self._full_refresh_pending = True
            return

        if self.parent_window is not None:
            try:
                self.parent_window.after_idle(self._render_tick_immediately)
            except Exception:
                pass
            return

        try:
            canvas = getattr(self.fig, "canvas", None)
            if canvas is not None:
                self._render_tick_immediately()
            else:
                self._render_tick_immediately()
        except Exception:
            pass

    def _append_current_prices(self, timestamp=None):
        """Добавляет новую точку данных на график сразу при получении цены."""
        if not self.running:
            return

        with self._data_lock:
            if timestamp is None:
                current_time = datetime.now()
            else:
                current_time = timestamp

            try:
                current_time_num = mdates.date2num(current_time)
            except Exception:
                current_time = datetime.now()
                current_time_num = mdates.date2num(current_time)

            self.times.append(current_time)
            self.time_nums.append(current_time_num)

            def append_price(exchange_key, price_attr, price_list):
                if self.exchange_visibility.get(exchange_key, True):
                    price_value = getattr(self, price_attr)
                    if price_value is not None:
                        price_list.append(price_value)
                    else:
                        price_list.append(price_list[-1] if price_list else None)
                else:
                    price_list.append(None)

            append_price('mexc', 'mexc_price', self.mexc_prices)
            append_price('binance', 'binance_price', self.binance_prices)
            append_price('bybit', 'bybit_price', self.bybit_prices)
            append_price('okx', 'okx_price', self.okx_prices)
            append_price('bitget', 'bitget_price', self.bitget_prices)
            append_price('gate', 'gate_price', self.gate_prices)
            append_price('bingx', 'bingx_price', self.bingx_prices)

            if self.exchange_visibility.get('dex', True):
                if self.dex_price is not None:
                    self.dex_prices.append(self.dex_price)
                else:
                    self.dex_prices.append(self.dex_prices[-1] if self.dex_prices else None)
            else:
                self.dex_prices.append(None)

            self._pending_data_points += 1

            if len(self.times) > self.max_points:
                self._enforce_point_limit()

    def _render_tick_immediately(self):
        """Добавляет новую точку и перерисовывает график без ожидания следующего кадра."""
        self._immediate_render_scheduled = False

        if not self.data_dirty or not self.running:
            if self._window_drag_active:
                self._full_refresh_pending = True
            return

        try:
            if self._immediate_render_in_progress:
                return

            self._immediate_render_in_progress = True
            self._last_immediate_render = time.perf_counter()

            frame = self._manual_frame_counter
            self._immediate_render_mode = True

            self.animate(frame)

            canvas = getattr(self.fig, "canvas", None)
            if canvas is not None:
                canvas.draw_idle()
        finally:
            self._immediate_render_mode = False
            self._full_refresh_pending = True
            self._immediate_render_in_progress = False

    def _reset_bingx_restart_state(self):
        timer = getattr(self, "_bingx_restart_timer", None)
        if timer and timer.is_alive():
            timer.cancel()
        self._bingx_restart_timer = None
        self._bingx_restart_pending = False

    def _restart_bingx_connection(self, token_symbol, delay=0.0, reason=None):
        if not self.running:
            return

        if not self.bingx_connected:
            return

        # Не переподключаемся если биржа невидима
        if not self.exchange_visibility.get('bingx', True):
            return

        if self._bingx_restart_pending:
            return

        self._bingx_restart_pending = True

        def _do_restart():
            if not self.running:
                self._reset_bingx_restart_state()
                return
            # Не переподключаемся если биржа невидима
            if not self.exchange_visibility.get('bingx', True):
                self._reset_bingx_restart_state()
                return
            with self._bingx_reconnect_lock:
                try:
                    if self.ws_bingx:
                        try:
                            self.ws_bingx.keep_running = False
                        except Exception:
                            pass
                        try:
                            self.ws_bingx.close()
                        except Exception as e:
                            logger.debug(f"Error closing BingX socket: {e}")
                        finally:
                            self.ws_bingx = None
                finally:
                    msg = "Restarting BingX WebSocket connection"
                    if reason:
                        msg += f" ({reason})"
                    logger.info(msg)
                    self._exchange_last_update['bingx'] = time.time()
                    self._start_bingx_websocket(token_symbol)
                    self._reset_bingx_restart_state()

        if delay > 0:
            timer = threading.Timer(delay, _do_restart)
            timer.daemon = True
            timer.start()
            self._bingx_restart_timer = timer
        else:
            _do_restart()

    def _start_bingx_watchdog(self, token_symbol):
        if self._bingx_watchdog_running:
            return

        def watchdog_loop():
            try:
                while self.running:
                    # Проверяем видимость биржи перед переподключением
                    if self.exchange_visibility.get('bingx', True):
                        last_update = self._exchange_last_update.get('bingx', 0.0)
                        if last_update and (time.time() - last_update) > self.exchange_stale_timeout:
                            logger.warning("BingX price stale – restarting connection")
                            self._exchange_last_update['bingx'] = time.time()
                            self._restart_bingx_connection(token_symbol)
                    time.sleep(5.0)
            finally:
                self._bingx_watchdog_running = False

        self._bingx_watchdog_running = True
        threading.Thread(target=watchdog_loop, daemon=True).start()
    
    def on_scroll(self, event):
        """Обработка прокрутки колесика мыши для масштабирования"""
        if event.inaxes != self.ax:
            return
        
        # Определяем направление прокрутки
        if event.button == 'up':
            # Приближение
            scale_factor = 0.8
        elif event.button == 'down':
            # Отдаление
            scale_factor = 1.2
        else:
            return
        
        # Получаем текущие границы
        xlim = self.ax.get_xlim()
        ylim = self.ax.get_ylim()
        
        # Вычисляем центр масштабирования
        x_center = event.xdata if event.xdata else (xlim[0] + xlim[1]) / 2
        y_center = event.ydata if event.ydata else (ylim[0] + ylim[1]) / 2
        
        # Применяем масштабирование
        x_range = (xlim[1] - xlim[0]) * scale_factor
        y_range = (ylim[1] - ylim[0]) * scale_factor
        
        new_xlim = [x_center - x_range/2, x_center + x_range/2]
        new_ylim = [y_center - y_range/2, y_center + y_range/2]
        
        # Если у нас есть данные, убеждаемся что правая граница не выходит за пределы данных
        if self.time_nums:
            max_time = self.time_nums[-1]
            # Если правая граница выходит за пределы данных, корректируем её
            if new_xlim[1] > max_time:
                # Сдвигаем окно так, чтобы правая граница была на последней точке данных
                time_diff = new_xlim[1] - new_xlim[0]
                new_xlim[1] = max_time
                new_xlim[0] = max_time - time_diff
        
        # Устанавливаем новые границы
        self.ax.set_xlim(new_xlim)
        self.ax.set_ylim(new_ylim)
        
        # Сохраняем ручные границы
        self.manual_zoom = True
        self.manual_xlim = new_xlim
        self.manual_ylim = new_ylim
        
        # Обновляем график
        self.fig.canvas.draw()
    
    def on_press(self, event):
        """Обработка нажатия кнопки мыши для начала панорамирования"""
        if event.inaxes != self.ax:
            return
        
        if event.button == 1:  # Левая кнопка мыши — панорамирование
            self.pan_start = (event.xdata, event.ydata)
            self.pan_active = True
        elif event.button == 3:  # Правая кнопка — быстрый сброс зума
            self.reset_zoom()
    
    def on_release(self, event):
        """Обработка отпускания кнопки мыши"""
        self.pan_active = False
        self.pan_start = None
    
    def on_motion(self, event):
        """Обработка движения мыши для панорамирования"""
        if not self.pan_active or not self.pan_start or event.inaxes != self.ax:
            return
        
        if event.xdata is None or event.ydata is None:
            return
        
        # Вычисляем смещение
        dx = event.xdata - self.pan_start[0]
        dy = event.ydata - self.pan_start[1]
        
        # Получаем текущие границы
        xlim = self.ax.get_xlim()
        ylim = self.ax.get_ylim()
        
        # Применяем смещение
        new_xlim = [xlim[0] - dx, xlim[1] - dx]
        new_ylim = [ylim[0] - dy, ylim[1] - dy]
        
        # Ограничиваем панорамирование границами данных
        if self.time_nums:
            min_time = self.time_nums[0]
            max_time = self.time_nums[-1]
            
            # Если левая граница выходит за пределы данных, корректируем
            if new_xlim[0] < min_time:
                time_diff = new_xlim[1] - new_xlim[0]
                new_xlim[0] = min_time
                new_xlim[1] = min_time + time_diff
            
            # Если правая граница выходит за пределы данных, корректируем
            if new_xlim[1] > max_time:
                time_diff = new_xlim[1] - new_xlim[0]
                new_xlim[1] = max_time
                new_xlim[0] = max_time - time_diff
        
        # Устанавливаем новые границы
        self.ax.set_xlim(new_xlim)
        self.ax.set_ylim(new_ylim)
        
        # Сохраняем ручные границы
        self.manual_zoom = True
        self.manual_xlim = new_xlim
        self.manual_ylim = new_ylim
        
        # Обновляем начальную точку
        self.pan_start = (event.xdata, event.ydata)
        
        # Обновляем график
        self.fig.canvas.draw()
    
    def reset_zoom(self):
        """Сброс масштаба к автоматическому"""
        self.manual_zoom = False
        self.manual_xlim = None
        self.manual_ylim = None
        self.ax.relim()
        self.ax.autoscale_view()
        self.fig.canvas.draw()
    
    def on_click(self, event):
        """Обработка кликов мыши - открытие графика спредов при двойном клике на область спреда"""
        import time
        
        # Проверяем, был ли это двойной клик
        current_time = time.time()
        time_diff = current_time - self.last_click_time
        
        if time_diff < self.double_click_threshold:
            # Это двойной клик!
            logger.info(f"Double click detected at ({event.x}, {event.y})")
            
            # Проверяем, попал ли клик в область таблицы спредов (нижний левый угол)
            if event.inaxes == self.ax:
                try:
                    inv = self.ax.transAxes.inverted()
                    axes_coords = inv.transform((event.x, event.y))

                    if (-0.05 <= axes_coords[0] <= 0.35 and
                        -0.05 <= axes_coords[1] <= 0.72):
                        logger.info("Click on spread table detected - opening spread chart")
                        self.pan_active = False
                        self.pan_start = None
                        self.open_spread_chart()
                except Exception as e:
                    logger.error(f"Error checking spread table click: {e}")
        
        self.last_click_time = current_time

    def on_key_press(self, event):
        """Горячие клавиши для масштабирования"""
        try:
            key = event.key.lower() if hasattr(event, 'key') and event.key else ''
            if key == 'r':
                # Полный сброс масштаба
                self.reset_zoom()
            elif key == 'a':
                # Вернуться к авто-прокрутке (последняя минута)
                self.manual_zoom = False
                self.manual_xlim = None
                self.manual_ylim = None
                # Немедленная перерисовка; animate подхватит автоскролл
                self.fig.canvas.draw_idle()
        except Exception:
            pass
    
    def open_spread_chart(self):
        """Открытие окна с графиком истории спредов"""
        # Если окно уже открыто, просто фокусируемся на нем
        if self.spread_chart_window and hasattr(self.spread_chart_window, 'window'):
            try:
                self.spread_chart_window.window.lift()
                self.spread_chart_window.window.focus_force()
                logger.info("Spread chart window already open - focusing")
                return
            except:
                # Окно было закрыто
                self.spread_chart_window = None
        
        # Определяем, какие пары спредов показывать на основе видимых бирж
        spread_pairs = []
        
        # Добавляем пары только для видимых бирж
        visible_exchanges = [ex for ex, visible in self.exchange_visibility.items() if visible]
        
        # MEXC vs другие биржи
        if 'mexc' in visible_exchanges:
            if 'dex' in visible_exchanges:
                spread_pairs.append(('mexc', 'dex'))
            if 'binance' in visible_exchanges:
                spread_pairs.append(('mexc', 'binance'))
            if 'bybit' in visible_exchanges:
                spread_pairs.append(('mexc', 'bybit'))
            if 'okx' in visible_exchanges:
                spread_pairs.append(('mexc', 'okx'))
            if 'bitget' in visible_exchanges:
                spread_pairs.append(('mexc', 'bitget'))
            if 'gate' in visible_exchanges:
                spread_pairs.append(('mexc', 'gate'))
        
        # Binance vs другие биржи (кроме MEXC, уже добавлено)
        if 'binance' in visible_exchanges:
            if 'dex' in visible_exchanges:
                spread_pairs.append(('binance', 'dex'))
            if 'bybit' in visible_exchanges:
                spread_pairs.append(('binance', 'bybit'))
            if 'okx' in visible_exchanges:
                spread_pairs.append(('binance', 'okx'))
            if 'bitget' in visible_exchanges:
                spread_pairs.append(('binance', 'bitget'))
            if 'gate' in visible_exchanges:
                spread_pairs.append(('binance', 'gate'))
        
        # Bybit vs другие биржи (кроме уже добавленных)
        if 'bybit' in visible_exchanges:
            if 'dex' in visible_exchanges:
                spread_pairs.append(('bybit', 'dex'))
            if 'okx' in visible_exchanges:
                spread_pairs.append(('bybit', 'okx'))
            if 'bitget' in visible_exchanges:
                spread_pairs.append(('bybit', 'bitget'))
            if 'gate' in visible_exchanges:
                spread_pairs.append(('bybit', 'gate'))
        
        # OKX vs другие биржи (кроме уже добавленных)
        if 'okx' in visible_exchanges:
            if 'dex' in visible_exchanges:
                spread_pairs.append(('okx', 'dex'))
            if 'bitget' in visible_exchanges:
                spread_pairs.append(('okx', 'bitget'))
            if 'gate' in visible_exchanges:
                spread_pairs.append(('okx', 'gate'))
        
        # Bitget vs DEX (если еще не добавлено)
        if 'bitget' in visible_exchanges:
            if 'dex' in visible_exchanges:
                spread_pairs.append(('bitget', 'dex'))
            if 'gate' in visible_exchanges:
                spread_pairs.append(('bitget', 'gate'))
        
        # BingX vs другие биржи
        if 'bingx' in visible_exchanges:
            if 'dex' in visible_exchanges:
                spread_pairs.append(('bingx', 'dex'))
            if 'mexc' in visible_exchanges:
                spread_pairs.append(('mexc', 'bingx'))
            if 'binance' in visible_exchanges:
                spread_pairs.append(('binance', 'bingx'))
            if 'bybit' in visible_exchanges:
                spread_pairs.append(('bybit', 'bingx'))
            if 'okx' in visible_exchanges:
                spread_pairs.append(('okx', 'bingx'))
            if 'bitget' in visible_exchanges:
                spread_pairs.append(('bitget', 'bingx'))
            if 'gate' in visible_exchanges:
                spread_pairs.append(('gate', 'bingx'))

        # Gate vs DEX (и другие уникальные пары)
        if 'gate' in visible_exchanges and 'dex' in visible_exchanges:
            spread_pairs.append(('gate', 'dex'))
        
        if not spread_pairs:
            logger.warning("No visible exchange pairs to show spread chart")
            return
        
        # Показываем ВСЕ пары спредов без ограничений
        
        logger.info(f"Opening spread chart with pairs: {spread_pairs}")
        
        # Импортируем класс графика спредов
        from charts.spread_chart import SpreadChart
        
        # Создаем окно графика спредов с передачей parent_gui для позиционирования
        self.spread_chart_window = SpreadChart(self, spread_pairs, parent_gui=self.parent_gui)
        
        # Регистрируем spread chart в GUI для управления "Always On Top"
        if self.parent_gui and hasattr(self.parent_gui, 'spread_charts'):
            self.parent_gui.spread_charts.append(self.spread_chart_window)
            # Применяем текущую настройку "Always On Top" из GUI
            if hasattr(self.parent_gui, 'spread_charts_always_on_top'):
                self.spread_chart_window.always_on_top = self.parent_gui.spread_charts_always_on_top
                self.spread_chart_window.window.attributes('-topmost', self.parent_gui.spread_charts_always_on_top)
            # Применяем текущую видимость бирж
            if hasattr(self.parent_gui, 'get_exchange_visibility'):
                self.spread_chart_window.update_visibility(self.parent_gui.get_exchange_visibility())
        
        self.spread_chart_window.start()
        
        logger.info("Spread chart window opened")
    
    def update_visibility(self, exchange_visibility):
        """Обновление видимости линий на графике и управление WebSocket соединениями"""
        # Сохраняем текущее состояние видимости для сравнения
        old_visibility = self.exchange_visibility.copy() if hasattr(self, 'exchange_visibility') else {}
        self.exchange_visibility = exchange_visibility.copy() if isinstance(exchange_visibility, dict) else exchange_visibility
        
        # Управление WebSocket соединениями: отключаем если биржа стала невидимой, подключаем если стала видимой
        if hasattr(self, 'token_symbol'):
            token_symbol = self.token_symbol
            
            # MEXC
            was_visible = old_visibility.get('mexc', True)
            is_visible = exchange_visibility.get('mexc', True)
            if was_visible and not is_visible:
                # Биржа стала невидимой - отключаем WebSocket
                self._disconnect_exchange('mexc')
            elif not was_visible and is_visible:
                # Биржа стала видимой - подключаем WebSocket
                self.connect_mexc(token_symbol)
            
            # Binance
            was_visible = old_visibility.get('binance', True)
            is_visible = exchange_visibility.get('binance', True)
            if was_visible and not is_visible:
                self._disconnect_exchange('binance')
            elif not was_visible and is_visible:
                self.connect_binance(token_symbol)
            
            # Bybit
            was_visible = old_visibility.get('bybit', True)
            is_visible = exchange_visibility.get('bybit', True)
            if was_visible and not is_visible:
                self._disconnect_exchange('bybit')
            elif not was_visible and is_visible:
                self.connect_bybit(token_symbol)
            
            # OKX
            was_visible = old_visibility.get('okx', True)
            is_visible = exchange_visibility.get('okx', True)
            if was_visible and not is_visible:
                self._disconnect_exchange('okx')
            elif not was_visible and is_visible:
                self.connect_okx(token_symbol)
            
            # Bitget
            was_visible = old_visibility.get('bitget', True)
            is_visible = exchange_visibility.get('bitget', True)
            if was_visible and not is_visible:
                self._disconnect_exchange('bitget')
            elif not was_visible and is_visible:
                self.connect_bitget(token_symbol)
            
            # Gate
            was_visible = old_visibility.get('gate', True)
            is_visible = exchange_visibility.get('gate', True)
            if was_visible and not is_visible:
                self._disconnect_exchange('gate')
            elif not was_visible and is_visible:
                self.connect_gate(token_symbol)
            
            # BingX
            was_visible = old_visibility.get('bingx', True)
            is_visible = exchange_visibility.get('bingx', True)
            if was_visible and not is_visible:
                self._disconnect_exchange('bingx')
            elif not was_visible and is_visible:
                self.connect_bingx(token_symbol)
            
            # DEX
            was_visible = old_visibility.get('dex', True)
            is_visible = exchange_visibility.get('dex', True)
            if was_visible and not is_visible:
                self._disconnect_exchange('dex')
            elif not was_visible and is_visible:
                # Для DEX нужно знать адрес и chain_hint
                if hasattr(self, 'current_token_address'):
                    chain_hint = getattr(self, 'current_chain_hint', None)
                    self.connect_dex(self.current_token_address, chain_hint=chain_hint)
        
        # Обновляем видимость линий
        if hasattr(self, 'line_mexc'):
            self.line_mexc.set_visible(exchange_visibility.get('mexc', True))
        if hasattr(self, 'line_binance'):
            self.line_binance.set_visible(exchange_visibility.get('binance', True))
        if hasattr(self, 'line_bybit'):
            self.line_bybit.set_visible(exchange_visibility.get('bybit', True))
        if hasattr(self, 'line_okx'):
            self.line_okx.set_visible(exchange_visibility.get('okx', True))
        if hasattr(self, 'line_bitget'):
            self.line_bitget.set_visible(exchange_visibility.get('bitget', True))
        if hasattr(self, 'line_gate'):
            self.line_gate.set_visible(exchange_visibility.get('gate', True))
        if hasattr(self, 'line_bingx'):
            self.line_bingx.set_visible(exchange_visibility.get('bingx', True))
        if hasattr(self, 'line_dex'):
            self.line_dex.set_visible(exchange_visibility.get('dex', True))
        
        # Обновляем видимость меток и бейджей
        if hasattr(self, 'cex_price_label'):
            visible = exchange_visibility.get('mexc', True)
            self.cex_price_label.set_visible(visible)
            self.cex_guide.set_visible(visible)
            self.cex_badge.set_visible(visible)
        
        if hasattr(self, 'binance_price_label'):
            visible = exchange_visibility.get('binance', True)
            self.binance_price_label.set_visible(visible)
            self.binance_guide.set_visible(visible)
            self.binance_badge.set_visible(visible)
        
        if hasattr(self, 'bybit_price_label'):
            visible = exchange_visibility.get('bybit', True)
            self.bybit_price_label.set_visible(visible)
            self.bybit_guide.set_visible(visible)
            self.bybit_badge.set_visible(visible)
        
        if hasattr(self, 'okx_price_label'):
            visible = exchange_visibility.get('okx', True)
            self.okx_price_label.set_visible(visible)
            self.okx_guide.set_visible(visible)
            self.okx_badge.set_visible(visible)
        
        if hasattr(self, 'bitget_price_label'):
            visible = exchange_visibility.get('bitget', True)
            self.bitget_price_label.set_visible(visible)
            self.bitget_guide.set_visible(visible)
            self.bitget_badge.set_visible(visible)
        if hasattr(self, 'gate_price_label'):
            visible = exchange_visibility.get('gate', True)
            self.gate_price_label.set_visible(visible)
            self.gate_guide.set_visible(visible)
            self.gate_badge.set_visible(visible)
        if hasattr(self, 'bingx_price_label'):
            visible = exchange_visibility.get('bingx', True)
            self.bingx_price_label.set_visible(visible)
            self.bingx_guide.set_visible(visible)
            self.bingx_badge.set_visible(visible)
        
        if hasattr(self, 'dex_price_label'):
            visible = exchange_visibility.get('dex', True)
            self.dex_price_label.set_visible(visible)
            self.dex_guide.set_visible(visible)
            self.dex_badge.set_visible(visible)
        
        # Перерисовываем график
        if hasattr(self, 'fig'):
            self.fig.canvas.draw_idle()
    
    def _disconnect_exchange(self, exchange):
        """Отключение WebSocket соединения для биржи"""
        try:
            if exchange == 'mexc' and self.ws_mexc:
                logger.info(f"Disconnecting {exchange.upper()} WebSocket (visibility disabled)")
                self.ws_mexc.keep_running = False
                self.ws_mexc.close()
                self.ws_mexc = None
            elif exchange == 'binance' and self.ws_binance:
                logger.info(f"Disconnecting {exchange.upper()} WebSocket (visibility disabled)")
                self.ws_binance.keep_running = False
                self.ws_binance.close()
                self.ws_binance = None
            elif exchange == 'bybit' and self.ws_bybit:
                logger.info(f"Disconnecting {exchange.upper()} WebSocket (visibility disabled)")
                self.ws_bybit.keep_running = False
                self.ws_bybit.close()
                self.ws_bybit = None
            elif exchange == 'okx' and self.ws_okx:
                logger.info(f"Disconnecting {exchange.upper()} WebSocket (visibility disabled)")
                self.ws_okx.keep_running = False
                self.ws_okx.close()
                self.ws_okx = None
            elif exchange == 'bitget' and self.ws_bitget:
                logger.info(f"Disconnecting {exchange.upper()} WebSocket (visibility disabled)")
                self.ws_bitget.keep_running = False
                self.ws_bitget.close()
                self.ws_bitget = None
            elif exchange == 'gate' and self.ws_gate:
                logger.info(f"Disconnecting {exchange.upper()} WebSocket (visibility disabled)")
                self.ws_gate.keep_running = False
                self.ws_gate.close()
                self.ws_gate = None
            elif exchange == 'bingx' and self.ws_bingx:
                logger.info(f"Disconnecting {exchange.upper()} WebSocket (visibility disabled)")
                self.ws_bingx.keep_running = False
                self.ws_bingx.close()
                self.ws_bingx = None
                # Останавливаем watchdog
                self._bingx_watchdog_running = False
            elif exchange == 'dex':
                # DEX использует другой механизм, нужно остановить через background_monitor
                logger.info(f"Disconnecting {exchange.upper()} WebSocket (visibility disabled)")
                # DEX отключается через background_monitor, здесь только сбрасываем цену
                self.dex_price = None
        except Exception as e:
            logger.error(f"Error disconnecting {exchange.upper()} WebSocket: {e}")
    
    def connect_mexc(self, token_symbol):
        """Подключение к MEXC Futures WebSocket (из working_real_chart.py)"""
        # Добавляем уникальный идентификатор для этого соединения
        self.ws_id = f"{token_symbol}_{id(self)}"
        
        def on_message(ws, message):
            try:
                data = json.loads(message)
                
                # Обработка тикера (раз в ~1s)
                if data.get("channel") == "push.ticker" and "data" in data:
                    ticker_data = data["data"]
                    symbol_name = f"{token_symbol}_USDT"
                    if ticker_data.get("symbol") == symbol_name and "lastPrice" in ticker_data:
                        price = float(ticker_data["lastPrice"])
                        self.mexc_price = price
                        self._register_price_update('mexc', price)
                        # Немедленно обновляем GUI (как в старой версии для мгновенного отображения)
                        if hasattr(self, 'fig') and self.fig:
                            self.fig.canvas.draw_idle()
                        logger.debug(f"MEXC Futures Price: {price}")
                # Обработка сделок (tick-by-tick)
                elif data.get("channel") == "push.deal" and "data" in data:
                    deals = data["data"]
                    # формат обычно массив сделок; берём последнюю
                    if isinstance(deals, list) and len(deals) > 0:
                        last = deals[-1]
                        # возможные ключи: price / p
                        p = last.get("price") or last.get("p")
                        s = last.get("symbol") or last.get("s")
                        symbol_name = f"{token_symbol}_USDT"
                        if p is not None and (s is None or s == symbol_name):
                            try:
                                price = float(p)
                                old_price = self.mexc_price
                                self.mexc_price = price
                                self._register_price_update('mexc', price)
                                # Немедленно обновляем GUI при каждой сделке (как в старой версии)
                                if hasattr(self, 'fig') and self.fig:
                                    self.fig.canvas.draw_idle()
                                # Логируем только при изменении цены
                                if old_price != price:
                                    logger.debug(f"MEXC Deal Price: {price} (change: {price - old_price if old_price else 0})")
                            except Exception:
                                pass
                
                # Обработка pong ответа
                elif data.get("method") == "pong":
                    pass
                    
            except Exception as e:
                # MEXC message error (normal)
                pass
        
        def on_error(ws, error):
            # MEXC WebSocket error (normal)
            pass
        
        def on_close(ws, close_status_code, close_msg):
            logger.debug("MEXC WebSocket connection closed")
            # Переподключаемся только если биржа видима и график еще работает
            if self.running and self.exchange_visibility.get('mexc', True):
                threading.Timer(5.0, lambda: self.connect_mexc(token_symbol)).start()
        
        def on_open(ws):
            logger.debug(f"MEXC Futures WebSocket connected for {token_symbol} (ID: {self.ws_id})")
            symbol_name = f"{token_symbol}_USDT"
            subscribe_msg = {
                "method": "sub.ticker",
                "param": {
                    "symbol": symbol_name
                }
            }
            ws.send(json.dumps(subscribe_msg))
            logger.info(f"Subscribed to {symbol_name} ticker")
            # Дополнительно подписываемся на сделки (tick-by-tick)
            subscribe_deal = {
                "method": "sub.deal",
                "param": {
                    "symbol": symbol_name
                }
            }
            try:
                ws.send(json.dumps(subscribe_deal))
                logger.info(f"Subscribed to {symbol_name} deals")
            except Exception as e:
                logger.error(f"Subscribe deal error: {e}")
        
        def ping_loop():
            while self.running and self.ws_mexc:
                try:
                    ping_msg = {"method": "ping"}
                    self.ws_mexc.send(json.dumps(ping_msg))
                    time.sleep(10)
                except Exception as e:
                    logger.debug(f"MEXC ping error: {e}")
                    break
        
        def run_websocket():
            self.ws_mexc = websocket.WebSocketApp(
                "wss://contract.mexc.com/edge",
                on_message=on_message,
                on_error=on_error,
                on_close=on_close,
                on_open=on_open
            )
            threading.Thread(target=ping_loop, daemon=True).start()
            self.ws_mexc.run_forever()
        
        threading.Thread(target=run_websocket, daemon=True).start()
    
    def connect_binance(self, token_symbol):
        """Подключение к Binance Futures WebSocket для получения цены"""
        # Сначала устанавливаем флаг подключения, WebSocket сам определит, существует ли токен
        self.binance_connected = True
        self._start_binance_websocket(token_symbol)
    
    def _start_binance_websocket(self, token_symbol):
        """Запуск WebSocket соединения с Binance Futures"""
        def on_message(ws, message):
            try:
                data = json.loads(message)
                
                # Обработка сообщений от Binance Futures
                # Сообщения приходят напрямую, без обертки в 'stream' и 'data'
                if 'e' in data:
                    event_type = data['e']
                    
                    # Обработка 24hrTicker сообщений
                    if event_type == '24hrTicker':
                        if 'c' in data:
                            price = float(data['c'])
                            if price > 0:
                                self.binance_price = price
                                self._register_price_update('binance', price)
                                logger.info(f"Binance Futures ticker price for {token_symbol}: {price}")
                    
                    # Обработка trade сообщений
                    elif event_type == 'trade':
                        if 'p' in data:
                            price = float(data['p'])
                            if price > 0:
                                self.binance_price = price
                                self._register_price_update('binance', price)
                                logger.debug(f"Binance Futures trade price for {token_symbol}: {price}")
                        
            except Exception as e:
                # Binance message error (normal)
                pass
        
        def on_error(ws, error):
            # Binance WebSocket error (normal)
            pass
            # Если токен не найден, устанавливаем флаг и не переподключаемся
            if "Unknown symbol" in str(error) or "Invalid symbol" in str(error):
                logger.warning(f"Token {token_symbol} not found on Binance Futures, stopping reconnection attempts")
                self.binance_connected = False
                return
        
        def on_close(ws, close_status_code, close_msg):
            logger.info(f"Binance WebSocket closed for {token_symbol}")
            # Переподключаемся только если биржа видима и график еще работает
            if self.running and self.binance_connected and self.exchange_visibility.get('binance', True):
                threading.Timer(5.0, lambda: self._start_binance_websocket(token_symbol)).start()
        
        def on_open(ws):
            logger.info(f"Binance Futures WebSocket connected for {token_symbol}")
            symbol_name = f"{token_symbol.lower()}usdt"
            subscribe_msg = {
                "method": "SUBSCRIBE",
                "params": [
                    f"{symbol_name}@ticker",
                    f"{symbol_name}@trade"
                ],
                "id": 1
            }
            ws.send(json.dumps(subscribe_msg))
            logger.info(f"Subscribed to {symbol_name} ticker and trades on Binance Futures")
        
        def run_websocket():
            self.ws_binance = websocket.WebSocketApp(
                "wss://fstream.binance.com/ws",
                on_message=on_message,
                on_error=on_error,
                on_close=on_close,
                on_open=on_open
            )
            self.ws_binance.run_forever()
        
        threading.Thread(target=run_websocket, daemon=True).start()
    
    def connect_bybit(self, token_symbol):
        """Подключение к Bybit WebSocket для получения цены"""
        # Сначала устанавливаем флаг подключения, WebSocket сам определит, существует ли токен
        self.bybit_connected = True
        self._start_bybit_websocket(token_symbol)
    
    def _start_bybit_websocket(self, token_symbol):
        """Запуск WebSocket соединения с Bybit"""
        def on_message(ws, message):
            try:
                data = json.loads(message)
                
                # Обработка сообщений от Bybit
                if 'topic' in data and 'data' in data:
                    topic = data['topic']
                    
                    # Обработка ticker сообщений
                    if 'tickers' in topic:
                        if 'data' in data and len(data['data']) > 0:
                            ticker_data = data['data'][0]
                            if 'lastPrice' in ticker_data:
                                price = float(ticker_data['lastPrice'])
                                if price > 0:
                                    self.bybit_price = price
                                    self._register_price_update('bybit', price)
                                    logger.info(f"Bybit ticker price for {token_symbol}: {price}")
                    
                    # Обработка trade сообщений
                    elif 'publicTrade' in topic:
                        if 'data' in data and len(data['data']) > 0:
                            trade_data = data['data'][0]
                            if 'p' in trade_data:
                                price = float(trade_data['p'])
                                if price > 0:
                                    self.bybit_price = price
                                    self._register_price_update('bybit', price)
                                    logger.debug(f"Bybit trade price for {token_symbol}: {price}")
                        
            except Exception as e:
                # Bybit message error (normal)
                pass
        
        def on_error(ws, error):
            # Bybit WebSocket error (normal)
            pass
            # Если токен не найден, устанавливаем флаг и не переподключаемся
            if "Unknown symbol" in str(error) or "Invalid symbol" in str(error):
                logger.warning(f"Token {token_symbol} not found on Bybit, stopping reconnection attempts")
                self.bybit_connected = False
                return
        
        def on_close(ws, close_status_code, close_msg):
            logger.info(f"Bybit WebSocket connection closed: {close_status_code} - {close_msg}")
            # Переподключаемся только если биржа видима и график еще работает
            if self.running and self.bybit_connected and self.exchange_visibility.get('bybit', True):
                threading.Timer(5.0, lambda: self.connect_bybit(token_symbol)).start()
        
        def on_open(ws):
            logger.info(f"Bybit WebSocket connected for {token_symbol}")
            symbol_name = f"{token_symbol}USDT"
            subscribe_msg = {
                "op": "subscribe",
                "args": [
                    f"tickers.{symbol_name}",
                    f"publicTrade.{symbol_name}"
                ]
            }
            ws.send(json.dumps(subscribe_msg))
            logger.info(f"Subscribed to {symbol_name} ticker and trades on Bybit")
        
        def run_websocket():
            self.ws_bybit = websocket.WebSocketApp(
                "wss://stream.bybit.com/v5/public/linear",
                on_message=on_message,
                on_error=on_error,
                on_close=on_close,
                on_open=on_open
            )
            self.ws_bybit.run_forever()
        
        threading.Thread(target=run_websocket, daemon=True).start()
    
    def connect_okx(self, token_symbol):
        """Подключение к OKX Futures WebSocket для получения цены"""
        # Сначала устанавливаем флаг подключения, WebSocket сам определит, существует ли токен
        self.okx_connected = True
        self._start_okx_websocket(token_symbol)
    
    def _start_okx_websocket(self, token_symbol):
        """Запуск WebSocket соединения с OKX Futures"""
        def on_message(ws, message):
            try:
                data = json.loads(message)
                
                # Обработка сообщений от OKX Futures
                if 'arg' in data and 'data' in data:
                    arg = data['arg']
                    
                    # Обработка ticker сообщений
                    if arg.get('channel') == 'tickers':
                        if 'data' in data and len(data['data']) > 0:
                            ticker_data = data['data'][0]
                            if 'last' in ticker_data:
                                price = float(ticker_data['last'])
                                if price > 0:
                                    self.okx_price = price
                                    self._register_price_update('okx', price)
                                    logger.info(f"OKX Futures ticker price for {token_symbol}: {price}")
                    
                    # Обработка trade сообщений
                    elif arg.get('channel') == 'trades':
                        if 'data' in data and len(data['data']) > 0:
                            trade_data = data['data'][0]
                            if 'px' in trade_data:
                                price = float(trade_data['px'])
                                if price > 0:
                                    self.okx_price = price
                                    self._register_price_update('okx', price)
                                    logger.debug(f"OKX Futures trade price for {token_symbol}: {price}")
                        
            except Exception as e:
                # OKX message error (normal)
                pass
        
        def on_error(ws, error):
            # OKX WebSocket error (normal)
            pass
            # Если токен не найден, устанавливаем флаг и не переподключаемся
            if "Invalid symbol" in str(error) or "Symbol not found" in str(error):
                logger.warning(f"Token {token_symbol} not found on OKX Futures, stopping reconnection attempts")
                self.okx_connected = False
                return
        
        def on_close(ws, close_status_code, close_msg):
            logger.info(f"OKX Futures WebSocket connection closed: {close_status_code} - {close_msg}")
            # Переподключаемся только если биржа видима и график еще работает
            if self.running and self.okx_connected and self.exchange_visibility.get('okx', True):
                threading.Timer(5.0, lambda: self.connect_okx(token_symbol)).start()
        
        def on_open(ws):
            logger.info(f"OKX Futures WebSocket connected for {token_symbol}")
            symbol_name = f"{token_symbol}-USDT-SWAP"
            subscribe_msg = {
                "op": "subscribe",
                "args": [
                    {"channel": "tickers", "instId": symbol_name},
                    {"channel": "trades", "instId": symbol_name}
                ]
            }
            ws.send(json.dumps(subscribe_msg))
            logger.info(f"Subscribed to {symbol_name} ticker and trades on OKX Futures")
        
        def run_websocket():
            self.ws_okx = websocket.WebSocketApp(
                "wss://ws.okx.com:8443/ws/v5/public",
                on_message=on_message,
                on_error=on_error,
                on_close=on_close,
                on_open=on_open
            )
            self.ws_okx.run_forever()
        
        threading.Thread(target=run_websocket, daemon=True).start()
    
    def connect_bitget(self, token_symbol):
        """Подключение к Bitget Futures WebSocket для получения цены"""
        # Сначала устанавливаем флаг подключения, WebSocket сам определит, существует ли токен
        self._reset_bitget_restart_state()
        self.bitget_connected = True
        self.bitget_token_symbol = token_symbol
        self._exchange_last_update['bitget'] = time.time()
        self._start_bitget_websocket(token_symbol)
        self._start_bitget_watchdog(token_symbol)
    
    def connect_gate(self, token_symbol):
        """Подключение к Gate.io Futures WebSocket для получения цены"""
        self.gate_connected = True
        self._start_gate_websocket(token_symbol)
    
    def _start_gate_websocket(self, token_symbol):
        """Запуск WebSocket соединения с Gate.io"""
        def on_message(ws, message):
            try:
                data = json.loads(message)
                items = []
                if isinstance(data.get('result'), list):
                    items = data['result']
                elif isinstance(data.get('result'), dict):
                    items = [data['result']]
                elif isinstance(data.get('data'), list):
                    items = data['data']
                elif isinstance(data.get('data'), dict):
                    items = [data['data']]
                for ticker in items:
                    contract = ticker.get('contract') or ''
                    price_str = ticker.get('last') or ticker.get('last_price')
                    if contract == f"{token_symbol}_USDT" and price_str:
                        price = float(price_str)
                        if price > 0:
                            self.gate_price = price
                            self._register_price_update('gate', price)
            except Exception:
                pass
        
        def on_error(ws, error):
            pass
        
        def on_close(ws, close_status_code, close_msg):
            logger.info(f"Gate.io WebSocket connection closed: {close_status_code} - {close_msg}")
            # Переподключаемся только если биржа видима и график еще работает
            if self.running and self.exchange_visibility.get('gate', True):
                threading.Timer(5.0, lambda: self.connect_gate(token_symbol)).start()
        
        def on_open(ws):
            logger.info(f"Gate.io WebSocket connected for {token_symbol}")
            subscribe_msg = {
                "time": int(time.time()),
                "channel": "futures.tickers",
                "event": "subscribe",
                "payload": [f"{token_symbol}_USDT"]
            }
            ws.send(json.dumps(subscribe_msg))
            logger.info(f"Subscribed to {token_symbol}_USDT ticker on Gate.io")
        
        def run_websocket():
            self.ws_gate = websocket.WebSocketApp(
                "wss://fx-ws.gateio.ws/v4/ws/usdt",
                on_message=on_message,
                on_error=on_error,
                on_close=on_close,
                on_open=on_open
            )
            self.ws_gate.run_forever()
        
        threading.Thread(target=run_websocket, daemon=True).start()

    def _reset_bitget_restart_state(self):
        timer = getattr(self, "_bitget_restart_timer", None)
        if timer and timer.is_alive():
            timer.cancel()
        self._bitget_restart_timer = None
        self._bitget_restart_pending = False

    def _restart_bitget_connection(self, token_symbol, delay=0.0, reason=None):
        if not self.running:
            return

        if not self.bitget_connected:
            return

        # Не переподключаемся если биржа невидима
        if not self.exchange_visibility.get('bitget', True):
            return

        if self._bitget_restart_pending:
            return

        if not token_symbol:
            token_symbol = getattr(self, 'bitget_token_symbol', None)

        if not token_symbol:
            return

        self._bitget_restart_pending = True

        def _do_restart():
            if not self.running:
                self._reset_bitget_restart_state()
                return
            # Не переподключаемся если биржа невидима
            if not self.exchange_visibility.get('bitget', True):
                self._reset_bitget_restart_state()
                return
            with self._bitget_reconnect_lock:
                try:
                    if self.ws_bitget:
                        try:
                            self.ws_bitget.keep_running = False
                        except Exception:
                            pass
                        try:
                            self.ws_bitget.close()
                        except Exception as e:
                            logger.debug(f"Error closing Bitget socket: {e}")
                        finally:
                            self.ws_bitget = None
                finally:
                    msg = "Restarting Bitget WebSocket connection"
                    if reason:
                        msg += f" ({reason})"
                    logger.info(msg)
                    self._exchange_last_update['bitget'] = time.time()
                    self._start_bitget_websocket(token_symbol)
                    self._reset_bitget_restart_state()

        if delay > 0:
            timer = threading.Timer(delay, _do_restart)
            timer.daemon = True
            timer.start()
            self._bitget_restart_timer = timer
        else:
            _do_restart()

    def _start_bitget_watchdog(self, token_symbol):
        if self._bitget_watchdog_running:
            return

        if not token_symbol:
            token_symbol = getattr(self, 'bitget_token_symbol', None)

        if not token_symbol:
            return

        def watchdog_loop():
            try:
                while self.running and self.bitget_connected:
                    # Проверяем видимость биржи перед переподключением
                    if self.exchange_visibility.get('bitget', True):
                        last_update = self._exchange_last_update.get('bitget', 0.0)
                        if last_update and (time.time() - last_update) > self.exchange_stale_timeout:
                            logger.warning("Bitget price stale – restarting connection")
                            self._exchange_last_update['bitget'] = time.time()
                            self._restart_bitget_connection(token_symbol, reason='stale data')
                    time.sleep(5.0)
            finally:
                self._bitget_watchdog_running = False

        self._bitget_watchdog_running = True
        threading.Thread(target=watchdog_loop, daemon=True).start()

    def reconnect_bitget(self, delay=0.0, reason='manual reconnect'):
        if not self.running:
            return

        token_symbol = getattr(self, 'bitget_token_symbol', None) or getattr(self, 'token_symbol', None)
        if not token_symbol:
            return

        if not self.bitget_connected:
            self.connect_bitget(token_symbol)
            return

        self._restart_bitget_connection(token_symbol, delay=delay, reason=reason)

    def _start_bitget_websocket(self, token_symbol):
        """Запуск WebSocket соединения с Bitget FUTURES"""
        def on_message(ws, message):
            try:
                data = json.loads(message)
                
                # Обработка сообщений от Bitget FUTURES
                if 'data' in data and isinstance(data['data'], list) and len(data['data']) > 0:
                    ticker_data = data['data'][0]
                    # Для фьючерсов используется поле 'lastPr'
                    if 'lastPr' in ticker_data:
                        price = float(ticker_data['lastPr'])
                        if price > 0:
                            self.bitget_price = price
                            self._register_price_update('bitget', price)
                            logger.info(f"Bitget Futures ticker price for {token_symbol}: {price}")
                        
            except Exception as e:
                # Bitget message error (normal)
                pass
        
        def on_error(ws, error):
            if not self.running:
                return

            message = str(error) if error is not None else ''

            if "Invalid symbol" in message or "Symbol not found" in message:
                logger.warning(
                    f"Token {token_symbol} not found on Bitget Futures, stopping reconnection attempts"
                )
                self.bitget_connected = False
                return

            benign_markers = (
                'Connection is already closed',
                "'NoneType' object has no attribute 'sock'",
                'timed out'
            )

            if any(marker in message for marker in benign_markers):
                logger.debug(f"Bitget WebSocket benign error: {message or error}")
                return

            logger.error(f"Bitget WebSocket error: {message or error}")
            # Переподключаемся только если биржа видима и график еще работает
            if self.running and self.bitget_connected and self.exchange_visibility.get('bitget', True):
                self._restart_bitget_connection(token_symbol, delay=5.0, reason='error')
        
        def on_close(ws, close_status_code, close_msg):
            logger.info(f"Bitget Futures WebSocket connection closed: {close_status_code} - {close_msg}")
            # Переподключаемся только если биржа видима и график еще работает
            if self.running and self.bitget_connected and self.exchange_visibility.get('bitget', True):
                self._restart_bitget_connection(token_symbol, delay=5.0, reason='closed')
        
        def on_open(ws):
            logger.info(f"Bitget FUTURES WebSocket connected for {token_symbol}")
            # Отправляем подписку на фьючерсный тикер
            subscribe_msg = {
                "op": "subscribe",
                "args": [{"instType": "USDT-FUTURES", "channel": "ticker", "instId": f"{token_symbol}USDT"}]
            }
            try:
                ws.send(json.dumps(subscribe_msg))
            except Exception as send_error:
                logger.error(f"Failed to subscribe Bitget ticker: {send_error}")
                if self.running and self.bitget_connected and self.exchange_visibility.get('bitget', True):
                    self._restart_bitget_connection(token_symbol, delay=5.0, reason='subscribe failed')
                return
            logger.info(f"Subscribed to {token_symbol}USDT ticker on Bitget Futures")
            self._exchange_last_update['bitget'] = time.time()
        
        def run_websocket():
            ws = websocket.WebSocketApp(
                "wss://ws.bitget.com/v2/ws/public",
                on_message=on_message,
                on_error=on_error,
                on_close=on_close,
                on_open=on_open
            )
            self.ws_bitget = ws
            try:
                ws.run_forever(ping_interval=20, ping_timeout=10)
            except Exception as exc:
                logger.error(f"Bitget WebSocket run_forever exception: {exc}")
                if self.running and self.bitget_connected:
                    self._restart_bitget_connection(token_symbol, delay=5.0, reason='run_forever exception')
            finally:
                if self.ws_bitget is ws:
                    self.ws_bitget = None
        
        threading.Thread(target=run_websocket, daemon=True).start()
    
    def connect_bingx(self, token_symbol):
        """Подключение к BingX Futures WebSocket для получения цены"""
        # Сначала устанавливаем флаг подключения, WebSocket сам определит, существует ли токен
        self.bingx_connected = True
        self._reset_bingx_restart_state()
        self.bingx_token_symbol = token_symbol
        self._exchange_last_update['bingx'] = time.time()
        self._start_bingx_websocket(token_symbol)
        self._start_bingx_watchdog(token_symbol)
    
    def _start_bingx_websocket(self, token_symbol):
        """Запуск WebSocket соединения с BingX FUTURES"""
        def on_message(ws, message):
            try:
                # BingX отправляет данные в GZIP-сжатом виде
                import gzip
                if isinstance(message, bytes):
                    try:
                        message = gzip.decompress(message).decode('utf-8')
                    except:
                        return
                
                data = json.loads(message)
                
                # Обработка ticker сообщений от BingX FUTURES
                if data.get('code') == 0 and '@ticker' in data.get('dataType', ''):
                    if 'data' in data and isinstance(data['data'], dict):
                        ticker_data = data['data']
                        # Цена в поле 'c' (close price)
                        price_str = ticker_data.get('c', '')
                        if price_str:
                            price = float(price_str)
                            if price > 0:
                                self.bingx_price = price
                                self._register_price_update('bingx', price)
                        
            except Exception as e:
                # BingX message error (normal)
                pass
        
        def on_error(ws, error):
            if not self.running:
                return

            message = str(error) if error is not None else ''

            benign_markers = (
                'Connection is already closed',
                "'NoneType' object has no attribute 'sock'",
                'timed out'
            )

            if any(marker in message for marker in benign_markers):
                logger.debug(f"BingX WebSocket benign error: {message or error}")
                return

            if "Invalid symbol" in message or "Symbol not found" in message:
                logger.warning(
                    f"Token {token_symbol} not found on BingX Futures, stopping reconnection attempts"
                )
                self.bingx_connected = False
                return

            logger.error(f"BingX WebSocket error: {message or error}")
            # Переподключаемся только если биржа видима и график еще работает
            if self.running and self.bingx_connected and self.exchange_visibility.get('bingx', True):
                self._restart_bingx_connection(token_symbol, delay=5.0, reason='error')
        
        def on_close(ws, close_status_code, close_msg):
            logger.info(f"BingX Futures WebSocket connection closed: {close_status_code} - {close_msg}")
            # Переподключаемся только если биржа видима и график еще работает
            if self.running and self.bingx_connected and self.exchange_visibility.get('bingx', True):
                self._restart_bingx_connection(token_symbol, delay=5.0, reason='closed')
        
        def on_open(ws):
            logger.info(f"BingX FUTURES WebSocket connected for {token_symbol}")
            # Отправляем подписку на фьючерсный тикер
            subscribe_msg = {
                "id": "bingx_chart",
                "reqType": "sub",
                "dataType": f"{token_symbol}-USDT@ticker"
            }
            try:
                ws.send(json.dumps(subscribe_msg))
            except Exception as send_error:
                logger.error(f"Failed to subscribe BingX ticker: {send_error}")
                if self.running and self.exchange_visibility.get('bingx', True):
                    self._restart_bingx_connection(token_symbol, delay=5.0, reason='subscribe failed')
                return
            logger.info(f"Subscribed to {token_symbol}-USDT@ticker on BingX Futures")
            self._exchange_last_update['bingx'] = time.time()
        
        def run_websocket():
            ws = websocket.WebSocketApp(
                "wss://open-api-swap.bingx.com/swap-market",
                on_message=on_message,
                on_error=on_error,
                on_close=on_close,
                on_open=on_open
            )
            self.ws_bingx = ws
            try:
                ws.run_forever(ping_interval=20, ping_timeout=10)
            except Exception as exc:
                logger.error(f"BingX WebSocket run_forever exception: {exc}")
                if self.running:
                    self._restart_bingx_connection(token_symbol, delay=5.0, reason='run_forever exception')
            finally:
                if self.ws_bingx is ws:
                    self.ws_bingx = None
        
        threading.Thread(target=run_websocket, daemon=True).start()
    
    def parse_okx_price(self, token_address, chain_hint=None):
        """Парсинг цены с OKX Web3. Поддержка chain_hint: ethereum | bsc | solana | base | arbitrum | polygon"""
        try:
            # Определяем блокчейн
            chain = None
            if chain_hint:
                ch = chain_hint.strip().lower()
                # нормализуем известные варианты
                mapping = {
                    'ethereum': 'ethereum', 'eth': 'ethereum', 'erc20': 'ethereum',
                    'bsc': 'bsc', 'bep20': 'bsc', 'binance-smart-chain': 'bsc',
                    'sol': 'solana', 'solana': 'solana',
                    'base': 'base',
                    'arbitrum': 'arbitrum', 'arbitrum_one': 'arbitrum', 'arbitrum one': 'arbitrum',
                    'polygon': 'polygon', 'matic': 'polygon',
                    'ton': 'ton', 'toncoin': 'ton', 'the-open-network': 'ton'
                }
                chain = mapping.get(ch)
            if chain is None:
                # эвристика по адресу
                if len(token_address) == 44:
                    chain = 'solana'
                elif token_address.startswith('0x'):
                    # по умолчанию для EVM ставим bsc если не указан chain
                    chain = 'bsc'
                elif token_address.startswith('EQ'):
                    # TON адреса начинаются с EQ
                    chain = 'ton'
                else:
                    chain = 'bsc'
            
            okx_url = f"https://web3.okx.com/ru/token/{chain}/{token_address}"
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
                'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
                'Accept-Language': 'ru-RU,ru;q=0.8,en-US;q=0.5,en;q=0.3',
                'Accept-Encoding': 'gzip, deflate, br',
                'Connection': 'keep-alive',
                'Upgrade-Insecure-Requests': '1'
            }
            
            response = requests.get(okx_url, headers=headers, timeout=15)
            if response.status_code == 200 and response.text:
                soup = BeautifulSoup(response.content, 'html.parser')
                
                # Ищем цену в различных элементах страницы
                price_selectors = [
                    '.token-price',
                    '.price-value', 
                    '[data-testid="token-price"]',
                    '.token-price-value',
                    '.price',
                    '.token-info-price',
                    '.price-display',
                    '.token-detail-price',
                    '.market-price',
                    '.current-price',
                    '.token-price-current',
                    '.price-amount',
                    '.price-number',
                    '.value',
                    '.amount',
                    '[class*="price"]',
                    '[class*="value"]'
                ]
                
                for selector in price_selectors:
                    price_elem = soup.select_one(selector)
                    if price_elem:
                        price_text = price_elem.get_text().strip()
                        logger.debug(f"Found price element text: '{price_text}'")
                        # Извлекаем число из текста с более точным regex
                        price_match = re.search(r'(\d{1,3}(?:,\d{3})*(?:\.\d{2,8})?)', price_text.replace(',', ''))
                        if price_match:
                            price = float(price_match.group().replace(',', ''))
                            if price > 0:
                                logger.debug(f"OKX Price ({chain.upper()}): {price}")
                                return price
                
                # Поиск в title страницы
                if soup.title:
                    title_text = soup.title.string
                    match = re.search(r'\$([0-9,.]+)', title_text)
                    if match:
                        price = float(match.group(1).replace(',', '.'))
                        logger.debug(f"OKX Price ({chain.upper()}) from title: {price}")
                        return price
                
                # Поиск по regex в тексте страницы
                page_text = response.text
                price_patterns = [
                    r'\$?(\d{1,3}(?:,\d{3})*(?:\.\d{2,8})?)',  # Более точные десятичные
                    r'(\d+\.\d{2,8})',  # Минимум 2 знака после запятой
                    r'(\d+,\d{2,8})',   # Для запятых как разделители
                    r'price["\']?\s*[:=]\s*["\']?(\d+\.\d{2,8})',  # JSON-like patterns
                    r'"price"\s*:\s*"?(\d+\.\d{2,8})"?',  # JSON price fields
                    r'value["\']?\s*[:=]\s*["\']?(\d+\.\d{2,8})'   # Value fields
                ]
                
                for pattern in price_patterns:
                    matches = re.findall(pattern, page_text)
                    for match in matches:
                        try:
                            price = float(match.replace(',', ''))
                            if 0.000001 < price < 1000000:  # Разумный диапазон цен
                                logger.debug(f"OKX Price ({chain.upper()}) from regex: {price}")
                                return price
                        except ValueError:
                            continue
                
                logger.warning(f"Could not find price on OKX page for {chain}")
                return None
            else:
                # OKX request failed (normal)
                pass
                return None
        except Exception as e:
            logger.error(f"OKX parse error: {e}")
            return None
    
    def connect_dex(self, token_address, chain_hint=None):
        """Подключение к OKX Web3 для получения цены. chain_hint может указывать сеть: ethereum/bsc/solana/..."""
        if not token_address or str(token_address).upper() == 'FUTURES':
            logger.info("DEX polling disabled for this token (no on-chain address)")
            self.dex_price = None
            return

        if chain_hint and str(chain_hint).upper() == 'FUTURES':
            chain_hint = None

        def poll_dex_price():
            while self.running:
                try:
                    price = self.parse_okx_price(token_address, chain_hint=chain_hint)
                    if price and price != self.dex_price:  # Обновляем только при изменении
                        self.dex_price = price
                        self._register_price_update('dex', price)
                    # Убираем sleep - обновляем максимально часто
                except Exception as e:
                    logger.error(f"OKX polling error: {e}")
                    time.sleep(0.1)
                else:
                    time.sleep(0.5)
        
        threading.Thread(target=poll_dex_price, daemon=True).start()
    
    def _enforce_point_limit(self):
        with self._data_lock:
            if len(self.time_nums) <= self.max_points:
                return

            excess = len(self.time_nums) - self.max_points
            if excess <= 0:
                return

            del self.time_nums[:excess]
            del self.times[:excess]
            del self.mexc_prices[:excess]
            del self.binance_prices[:excess]
            del self.bybit_prices[:excess]
            del self.okx_prices[:excess]
            del self.bitget_prices[:excess]
            del self.gate_prices[:excess]
            del self.bingx_prices[:excess]
            del self.dex_prices[:excess]

    def animate(self, frame):
        """Анимация графика - обновляется только при новых данных"""
        if not self.running:
            return self.line_mexc, self.line_binance, self.line_bybit, self.line_okx, self.line_bitget, self.line_gate, self.line_bingx, self.line_dex
        
        if self._window_drag_active:
            # Не выполняем тяжёлую перерисовку во время перетаскивания окна
            self._full_refresh_pending = True
            return self.line_mexc, self.line_binance, self.line_bybit, self.line_okx, self.line_bitget, self.line_gate, self.line_bingx, self.line_dex

        if frame is None:
            frame = self._manual_frame_counter
        self._manual_frame_counter = frame + 1

        needs_refresh = self.data_dirty or self._full_refresh_pending
        if not needs_refresh:
            return self.line_mexc, self.line_binance, self.line_bybit, self.line_okx, self.line_bitget, self.line_gate, self.line_bingx, self.line_dex

        has_new_data = self._pending_data_points > 0
        current_time_num = self.time_nums[-1] if self.time_nums else None

        self._consume_changed_exchanges()
        
        # ОПТИМИЗАЦИЯ: Графики используют ТОЛЬКО свои WebSocket (как в старой версии)
        # Фоновый монитор используется только для загрузки истории и таблицы
        # НЕ перезаписываем цены из фонового монитора - они медленнее чем свои WebSocket!
        
        # Добавляем цены только если есть новые данные
        if current_time_num is None and self.time_nums:
            current_time_num = self.time_nums[-1]

        if self._immediate_render_mode:
            time_nums = self.time_nums
            
            # MEXC
            if self.exchange_visibility.get('mexc', True):
                self.line_mexc.set_data(time_nums, self.mexc_prices)
                self.line_mexc.set_visible(True)
            else:
                self.line_mexc.set_data([], [])
                self.line_mexc.set_visible(False)

            # Binance
            if self.exchange_visibility.get('binance', True):
                self.line_binance.set_data(time_nums, self.binance_prices)
                self.line_binance.set_visible(True)
            else:
                self.line_binance.set_data([], [])
                self.line_binance.set_visible(False)

            # Bybit
            if self.exchange_visibility.get('bybit', True):
                self.line_bybit.set_data(time_nums, self.bybit_prices)
                self.line_bybit.set_visible(True)
            else:
                self.line_bybit.set_data([], [])
                self.line_bybit.set_visible(False)

            # OKX
            if self.exchange_visibility.get('okx', True):
                self.line_okx.set_data(time_nums, self.okx_prices)
                self.line_okx.set_visible(True)
            else:
                self.line_okx.set_data([], [])
                self.line_okx.set_visible(False)

            # Bitget
            if self.exchange_visibility.get('bitget', True):
                self.line_bitget.set_data(time_nums, self.bitget_prices)
                self.line_bitget.set_visible(True)
            else:
                self.line_bitget.set_data([], [])
                self.line_bitget.set_visible(False)

            # Gate
            if self.exchange_visibility.get('gate', True):
                self.line_gate.set_data(time_nums, self.gate_prices)
                self.line_gate.set_visible(True)
            else:
                self.line_gate.set_data([], [])
                self.line_gate.set_visible(False)

            # BingX
            if self.exchange_visibility.get('bingx', True):
                self.line_bingx.set_data(time_nums, self.bingx_prices)
                self.line_bingx.set_visible(True)
            else:
                self.line_bingx.set_data([], [])
                self.line_bingx.set_visible(False)

            # DEX
            if self.exchange_visibility.get('dex', True):
                self.line_dex.set_data(time_nums, self.dex_prices)
                self.line_dex.set_visible(True)
            else:
                self.line_dex.set_data([], [])
                self.line_dex.set_visible(False)

            if not self.manual_zoom and current_time_num is not None:
                window_size = 60.0 / 86400.0
                self.ax.set_xlim(current_time_num - window_size, current_time_num)

            self._pending_data_points = 0
            self.data_dirty = False
            return self.line_mexc, self.line_binance, self.line_bybit, self.line_okx, self.line_bitget, self.line_gate, self.line_bingx, self.line_dex
        
        # Обновляем график только при наличии новых данных
        if len(self.times) > 0:
            # Убеждаемся, что все массивы имеют одинаковую длину
            lengths = [len(self.times), len(self.mexc_prices), len(self.dex_prices)]
            if len(self.binance_prices) > 0:
                lengths.append(len(self.binance_prices))
            if len(self.bybit_prices) > 0:
                lengths.append(len(self.bybit_prices))
            if len(self.okx_prices) > 0:
                lengths.append(len(self.okx_prices))
            if len(self.bitget_prices) > 0:
                lengths.append(len(self.bitget_prices))
            if len(self.gate_prices) > 0:
                lengths.append(len(self.gate_prices))
            if len(self.bingx_prices) > 0:
                lengths.append(len(self.bingx_prices))
            min_length = min(lengths)
            if min_length == 0:
                # Если нет данных, скрываем таблицу спредов
                if frame % 10 == 0:
                    for text_elem1, text_elem2 in self.spread_table_texts:
                        text_elem1.set_visible(False)
                        text_elem2.set_visible(False)
                self._pending_data_points = 0
                self.data_dirty = False
                self._full_refresh_pending = False
                return self.line_mexc, self.line_binance, self.line_bybit, self.line_okx, self.line_bitget, self.line_gate, self.line_bingx, self.line_dex
            
            # Обрезаем массивы до минимальной длины
            times_trimmed = self.times[-min_length:]
            mexc_prices_trimmed = self.mexc_prices[-min_length:]
            dex_prices_trimmed = self.dex_prices[-min_length:]
            
            # Обрезаем массив Binance если есть данные
            if len(self.binance_prices) >= min_length:
                binance_prices_trimmed = self.binance_prices[-min_length:]
            else:
                binance_prices_trimmed = []
            
            # Обрезаем массив Bybit если есть данные
            if len(self.bybit_prices) >= min_length:
                bybit_prices_trimmed = self.bybit_prices[-min_length:]
            else:
                bybit_prices_trimmed = []
            
            # Обрезаем массив OKX если есть данные
            if len(self.okx_prices) >= min_length:
                okx_prices_trimmed = self.okx_prices[-min_length:]
            else:
                okx_prices_trimmed = []
            
            # Обрезаем массив Bitget если есть данные
            if len(self.bitget_prices) >= min_length:
                bitget_prices_trimmed = self.bitget_prices[-min_length:]
            else:
                bitget_prices_trimmed = []
            
            if len(self.gate_prices) >= min_length:
                gate_prices_trimmed = self.gate_prices[-min_length:]
            else:
                gate_prices_trimmed = []
            
            if len(self.bingx_prices) >= min_length:
                bingx_prices_trimmed = self.bingx_prices[-min_length:]
            else:
                bingx_prices_trimmed = []
            
            times_np = np.array(times_trimmed)
            # Конвертируем None в NaN для правильной обработки
            mexc_prices_np = np.array([p if p is not None else np.nan for p in mexc_prices_trimmed])
            binance_prices_np = np.array([p if p is not None else np.nan for p in binance_prices_trimmed])
            bybit_prices_np = np.array([p if p is not None else np.nan for p in bybit_prices_trimmed])
            okx_prices_np = np.array([p if p is not None else np.nan for p in okx_prices_trimmed])
            bitget_prices_np = np.array([p if p is not None else np.nan for p in bitget_prices_trimmed])
            gate_prices_np = np.array([p if p is not None else np.nan for p in gate_prices_trimmed])
            bingx_prices_np = np.array([p if p is not None else np.nan for p in bingx_prices_trimmed])
            
            # Фильтруем данные DEX по времени - используем тот же массив времени
            if len(dex_prices_trimmed) > 0:
                # Синхронизируем DEX данные с CEX временем
                dex_prices_synced = []
                for i in range(len(times_trimmed)):
                    if i < len(dex_prices_trimmed):
                        dex_prices_synced.append(dex_prices_trimmed[i])
                    else:
                        dex_prices_synced.append(dex_prices_trimmed[-1] if dex_prices_trimmed else 0)
                
                dex_times_np = times_np
                dex_prices_np = np.array([p if p is not None else np.nan for p in dex_prices_synced])
            else:
                dex_times_np = np.array([])
                dex_prices_np = np.array([])
            
            # Обновляем линии с учетом видимости бирж
            # MEXC
            if self.exchange_visibility.get('mexc', True):
                self.line_mexc.set_data(times_np, mexc_prices_np)
                self.line_mexc.set_visible(True)
            else:
                self.line_mexc.set_data([], [])
                self.line_mexc.set_visible(False)
            
            # Binance
            if self.exchange_visibility.get('binance', True) and len(binance_prices_np) > 0:
                self.line_binance.set_data(times_np, binance_prices_np)
                self.line_binance.set_visible(True)
            else:
                self.line_binance.set_data([], [])
                self.line_binance.set_visible(False)
            
            # Bybit
            if self.exchange_visibility.get('bybit', True) and len(bybit_prices_np) > 0:
                self.line_bybit.set_data(times_np, bybit_prices_np)
                self.line_bybit.set_visible(True)
            else:
                self.line_bybit.set_data([], [])
                self.line_bybit.set_visible(False)
            
            # OKX
            if self.exchange_visibility.get('okx', True) and len(okx_prices_np) > 0:
                self.line_okx.set_data(times_np, okx_prices_np)
                self.line_okx.set_visible(True)
            else:
                self.line_okx.set_data([], [])
                self.line_okx.set_visible(False)
            
            # Bitget
            if self.exchange_visibility.get('bitget', True) and len(bitget_prices_np) > 0:
                self.line_bitget.set_data(times_np, bitget_prices_np)
                self.line_bitget.set_visible(True)
            else:
                self.line_bitget.set_data([], [])
                self.line_bitget.set_visible(False)
            
            # Gate
            if self.exchange_visibility.get('gate', True) and len(gate_prices_np) > 0:
                self.line_gate.set_data(times_np, gate_prices_np)
                self.line_gate.set_visible(True)
            else:
                self.line_gate.set_data([], [])
                self.line_gate.set_visible(False)
            
            # BingX
            if self.exchange_visibility.get('bingx', True) and len(bingx_prices_np) > 0:
                self.line_bingx.set_data(times_np, bingx_prices_np)
                self.line_bingx.set_visible(True)
            else:
                self.line_bingx.set_data([], [])
                self.line_bingx.set_visible(False)
            
            # DEX
            if self.exchange_visibility.get('dex', True) and len(dex_times_np) > 0:
                self.line_dex.set_data(dex_times_np, dex_prices_np)
                self.line_dex.set_visible(True)
            else:
                self.line_dex.set_data([], [])
                self.line_dex.set_visible(False)
            
            # Заливка fill_between (только если включена) - обновляем на каждом кадре
            if self.fill_enabled:
                # Удаляем старые заливки и создаем новые
                if self.fill_mexc is not None:
                    self.fill_mexc.remove()
                if self.fill_binance is not None:
                    self.fill_binance.remove()
                if self.fill_bybit is not None:
                    self.fill_bybit.remove()
                if self.fill_okx is not None:
                    self.fill_okx.remove()
                if self.fill_bitget is not None:
                    self.fill_bitget.remove()
                if self.fill_dex is not None:
                    self.fill_dex.remove()
                
                # Создаем новые заливки для видимых бирж
                if len(mexc_prices_np) > 0 and self.exchange_visibility.get('mexc', True):
                    self.fill_mexc = self.ax.fill_between(times_np, mexc_prices_np, alpha=0.2, color='#00FF00')
                if len(binance_prices_np) > 0 and self.exchange_visibility.get('binance', True):
                    self.fill_binance = self.ax.fill_between(times_np, binance_prices_np, alpha=0.2, color='#FFD700')
                if len(bybit_prices_np) > 0 and self.exchange_visibility.get('bybit', True):
                    self.fill_bybit = self.ax.fill_between(times_np, bybit_prices_np, alpha=0.2, color='#0080FF')
                if len(okx_prices_np) > 0 and self.exchange_visibility.get('okx', True):
                    self.fill_okx = self.ax.fill_between(times_np, okx_prices_np, alpha=0.2, color='#FFFFFF')
                if len(bitget_prices_np) > 0 and self.exchange_visibility.get('bitget', True):
                    self.fill_bitget = self.ax.fill_between(times_np, bitget_prices_np, alpha=0.2, color='#40E0D0')
                if len(dex_times_np) > 0 and self.exchange_visibility.get('dex', True):
                    self.fill_dex = self.ax.fill_between(dex_times_np, dex_prices_np, alpha=0.2, color='#FF0000')
            else:
                # Если выключено, удаляем существующие заливки
                if self.fill_mexc is not None:
                    self.fill_mexc.remove()
                    self.fill_mexc = None
                if self.fill_binance is not None:
                    self.fill_binance.remove()
                    self.fill_binance = None
                if self.fill_bybit is not None:
                    self.fill_bybit.remove()
                    self.fill_bybit = None
                if self.fill_okx is not None:
                    self.fill_okx.remove()
                    self.fill_okx = None
                if self.fill_bitget is not None:
                    self.fill_bitget.remove()
                    self.fill_bitget = None
                if self.fill_dex is not None:
                    self.fill_dex.remove()
                    self.fill_dex = None
            
            # Обновляем ось X чаще (каждые 2 кадра = 60мс) для плавного движения вправо
            if not self.manual_zoom and frame % 2 == 0:
                # Обновляем ось X - показываем ТОЛЬКО ПОСЛЕДНЮЮ МИНУТУ (скользящее окно)
                if len(times_np) > 1:
                    # Конвертируем ТОЛЬКО последнее время (не весь массив!)
                    current_time_mpl = mdates.date2num(times_np[-1])
                    # Окно в 1 минуту = 60 секунд = 60/86400 дней в matplotlib формате
                    window_size = 60.0 / 86400.0  # 1 минута
                    # Показываем от (сейчас - 1 минута) до (сейчас)
                    self.ax.set_xlim(current_time_mpl - window_size, current_time_mpl)
            
            # Обновляем ось Y реже для производительности (каждые 5 кадров = 150мс)
            if not self.manual_zoom and frame % 5 == 0:
                # Обновляем ось Y с улучшенным масштабом
                if (len(mexc_prices_np) > 0 or len(binance_prices_np) > 0 or len(bybit_prices_np) > 0 or
                    len(okx_prices_np) > 0 or len(bitget_prices_np) > 0 or len(bingx_prices_np) > 0 or len(dex_prices_np) > 0):
                    all_prices = []
                    sample_slice = slice(-self.axis_sample_size, None)
                    if len(mexc_prices_np) > 0 and self.exchange_visibility.get('mexc', True):
                        mexc_sample = mexc_prices_np[sample_slice]
                        mexc_filtered = mexc_sample[~np.isnan(mexc_sample)]
                        if len(mexc_filtered) > 0:
                            all_prices.append(mexc_filtered)
                    if len(binance_prices_np) > 0 and self.exchange_visibility.get('binance', True):
                        binance_sample = binance_prices_np[sample_slice]
                        binance_filtered = binance_sample[~np.isnan(binance_sample)]
                        if len(binance_filtered) > 0:
                            all_prices.append(binance_filtered)
                    if len(bybit_prices_np) > 0 and self.exchange_visibility.get('bybit', True):
                        bybit_sample = bybit_prices_np[sample_slice]
                        bybit_filtered = bybit_sample[~np.isnan(bybit_sample)]
                        if len(bybit_filtered) > 0:
                            all_prices.append(bybit_filtered)
                    if len(okx_prices_np) > 0 and self.exchange_visibility.get('okx', True):
                        okx_sample = okx_prices_np[sample_slice]
                        okx_filtered = okx_sample[~np.isnan(okx_sample)]
                        if len(okx_filtered) > 0:
                            all_prices.append(okx_filtered)
                    if len(bitget_prices_np) > 0 and self.exchange_visibility.get('bitget', True):
                        bitget_sample = bitget_prices_np[sample_slice]
                        bitget_filtered = bitget_sample[~np.isnan(bitget_sample)]
                        if len(bitget_filtered) > 0:
                            all_prices.append(bitget_filtered)
                    if len(gate_prices_np) > 0 and self.exchange_visibility.get('gate', True):
                        gate_sample = gate_prices_np[sample_slice]
                        gate_filtered = gate_sample[~np.isnan(gate_sample)]
                        if len(gate_filtered) > 0:
                            all_prices.append(gate_filtered)
                    if len(bingx_prices_np) > 0 and self.exchange_visibility.get('bingx', True):
                        bingx_sample = bingx_prices_np[sample_slice]
                        bingx_filtered = bingx_sample[~np.isnan(bingx_sample)]
                        if len(bingx_filtered) > 0:
                            all_prices.append(bingx_filtered)
                    if len(dex_prices_np) > 0 and self.exchange_visibility.get('dex', True):
                        dex_sample = dex_prices_np[sample_slice]
                        dex_filtered = dex_sample[~np.isnan(dex_sample)]
                        if len(dex_filtered) > 0:
                            all_prices.append(dex_filtered)
                    
                    if all_prices:
                        all_prices_combined = np.concatenate(all_prices)
                    else:
                        all_prices_combined = np.array([0])
                    min_price = np.min(all_prices_combined)
                    max_price = np.max(all_prices_combined)
                    
                    # Увеличиваем отступы для лучшей читаемости
                    price_range = max_price - min_price
                    if price_range > 0:
                        # Используем настройку из ползунка, если доступна
                        margin = getattr(self, 'y_margin', 0.5)
                        margin_value = price_range * margin
                    else:
                        margin_value = max_price * 0.1 if max_price > 0 else 0.1
                    
                    self.ax.set_ylim(min_price - margin_value, max_price + margin_value)
            else:
                # При ручном масштабировании проверяем, нужно ли обновить правую границу
                if len(times_np) > 0 and self.manual_xlim is not None:
                    current_xlim = self.ax.get_xlim()
                    max_time = max(times_np)
                    
                    # Если данные вышли за правую границу, обновляем её
                    if max_time > current_xlim[1]:
                        # Обновляем только правую границу, сохраняя левую
                        new_xlim = [current_xlim[0], max_time]
                        self.ax.set_xlim(new_xlim)
                        self.manual_xlim = new_xlim
                
                # Восстанавливаем ручные границы если они были установлены
                if self.manual_xlim is not None:
                    self.ax.set_xlim(self.manual_xlim)
                if self.manual_ylim is not None:
                    self.ax.set_ylim(self.manual_ylim)
            
            # Обновляем правые метки цен (MEXC/Binance/DEX) на текущих значениях
            y0, y1 = self.ax.get_ylim()
            current_values = {}
            
            if self._window_drag_active:
                current_values = {ex: None for ex in ('mexc', 'binance', 'bybit', 'okx', 'bitget', 'gate', 'bingx', 'dex')}
            else:
                if len(mexc_prices_np) > 0 and self.exchange_visibility.get('mexc', True):  # Обновляем метки на каждом кадре для видимости
                    current_mexc_val = float(mexc_prices_np[-1])
                    if not np.isnan(current_mexc_val):
                        current_values['mexc'] = current_mexc_val
                        self.cex_price_label.set_text(f"MEXC {current_mexc_val:.8f}")
                        self.cex_price_label.set_visible(True)
                        # Нормализуем позицию по Y в координатах оси
                        if y1 != y0:
                            cex_rel = (current_mexc_val - y0) / (y1 - y0)
                        else:
                            cex_rel = 0.5
                        self.cex_price_label.set_position((1.01, cex_rel))
                        # Обновляем направляющие
                        self.cex_guide.set_ydata([current_mexc_val, current_mexc_val])
                        self.cex_guide.set_visible(True)
                        # Бейдж MEXC - всегда обновляем
                        self.cex_badge.xy = (self.ax.get_xlim()[1], current_mexc_val)
                        self.cex_badge.set_text(f"{current_mexc_val:.8f}")
                        self.cex_badge.set_visible(True)
                    else:
                        current_values['mexc'] = None
                        # Скрываем элементы MEXC если нет валидных данных
                        self.cex_price_label.set_text('')
                        self.cex_price_label.set_visible(False)
                        self.cex_guide.set_ydata([np.nan, np.nan])
                        self.cex_guide.set_visible(False)
                        self.cex_badge.set_text('')
                        self.cex_badge.set_visible(False)
                else:
                    current_values['mexc'] = None
                    # Скрываем элементы MEXC если биржа отключена
                    self.cex_price_label.set_text('')
                    self.cex_price_label.set_visible(False)
                    self.cex_guide.set_ydata([np.nan, np.nan])
                    self.cex_guide.set_visible(False)
                    self.cex_badge.set_text('')
                    self.cex_badge.set_visible(False)
                
                if len(binance_prices_np) > 0 and self.exchange_visibility.get('binance', True):  # Показываем метку для Binance если есть данные
                    current_binance_val = float(binance_prices_np[-1])
                    if not np.isnan(current_binance_val):
                        current_values['binance'] = current_binance_val
                        self.binance_price_label.set_text(f"Binance {current_binance_val:.8f}")
                        self.binance_price_label.set_visible(True)
                        if y1 != y0:
                            binance_rel = (current_binance_val - y0) / (y1 - y0)
                        else:
                            binance_rel = 0.5
                        self.binance_price_label.set_position((1.01, binance_rel))
                        # Обновляем направляющие для Binance
                        self.binance_guide.set_ydata([current_binance_val, current_binance_val])
                        self.binance_guide.set_visible(True)
                        # Бейдж Binance - всегда обновляем
                        self.binance_badge.xy = (self.ax.get_xlim()[1], current_binance_val)
                        self.binance_badge.set_text(f"{current_binance_val:.8f}")
                        self.binance_badge.set_visible(True)
                    else:
                        current_values['binance'] = None
                        # Скрываем элементы Binance если нет валидных данных
                        self.binance_price_label.set_text('')
                        self.binance_price_label.set_visible(False)
                        self.binance_guide.set_ydata([np.nan, np.nan])
                        self.binance_guide.set_visible(False)
                        self.binance_badge.set_text('')
                        self.binance_badge.set_visible(False)
                else:
                    current_values['binance'] = None
                    # Скрываем элементы Binance если нет данных или биржа отключена
                    self.binance_price_label.set_text('')
                    self.binance_price_label.set_visible(False)
                    self.binance_guide.set_ydata([np.nan, np.nan])
                    self.binance_guide.set_visible(False)
                    self.binance_badge.set_text('')
                    self.binance_badge.set_visible(False)
                
                if len(bybit_prices_np) > 0 and self.exchange_visibility.get('bybit', True):  # Показываем метку для Bybit если есть данные
                    current_bybit_val = float(bybit_prices_np[-1])
                    if not np.isnan(current_bybit_val):
                        current_values['bybit'] = current_bybit_val
                        self.bybit_price_label.set_text(f"Bybit {current_bybit_val:.8f}")
                        self.bybit_price_label.set_visible(True)
                        if y1 != y0:
                            bybit_rel = (current_bybit_val - y0) / (y1 - y0)
                        else:
                            bybit_rel = 0.5
                        self.bybit_price_label.set_position((1.01, bybit_rel))
                        # Обновляем направляющие для Bybit
                        self.bybit_guide.set_ydata([current_bybit_val, current_bybit_val])
                        self.bybit_guide.set_visible(True)
                        # Бейдж Bybit - всегда обновляем
                        self.bybit_badge.xy = (self.ax.get_xlim()[1], current_bybit_val)
                        self.bybit_badge.set_text(f"{current_bybit_val:.8f}")
                        self.bybit_badge.set_visible(True)
                    else:
                        current_values['bybit'] = None
                        # Скрываем элементы Bybit если нет валидных данных
                        self.bybit_price_label.set_text('')
                        self.bybit_price_label.set_visible(False)
                        self.bybit_guide.set_ydata([np.nan, np.nan])
                        self.bybit_guide.set_visible(False)
                        self.bybit_badge.set_text('')
                        self.bybit_badge.set_visible(False)
                else:
                    current_values['bybit'] = None
                    # Скрываем элементы Bybit если нет данных или биржа отключена
                    self.bybit_price_label.set_text('')
                    self.bybit_price_label.set_visible(False)
                    self.bybit_guide.set_ydata([np.nan, np.nan])
                    self.bybit_guide.set_visible(False)
                    self.bybit_badge.set_text('')
                    self.bybit_badge.set_visible(False)
                
                if len(okx_prices_np) > 0 and self.exchange_visibility.get('okx', True):  # Показываем метку для OKX если есть данных
                    current_okx_val = float(okx_prices_np[-1])
                    if not np.isnan(current_okx_val):
                        current_values['okx'] = current_okx_val
                        self.okx_price_label.set_text(f"OKX {current_okx_val:.8f}")
                        self.okx_price_label.set_visible(True)
                        if y1 != y0:
                            okx_rel = (current_okx_val - y0) / (y1 - y0)
                        else:
                            okx_rel = 0.5
                        self.okx_price_label.set_position((1.01, okx_rel))
                        # Обновляем направляющие для OKX
                        self.okx_guide.set_ydata([current_okx_val, current_okx_val])
                        self.okx_guide.set_visible(True)
                        # Бейдж OKX - всегда обновляем
                        self.okx_badge.xy = (self.ax.get_xlim()[1], current_okx_val)
                        self.okx_badge.set_text(f"{current_okx_val:.8f}")
                        self.okx_badge.set_visible(True)
                    else:
                        current_values['okx'] = None
                        # Скрываем элементы OKX если нет валидных данных
                        self.okx_price_label.set_text('')
                        self.okx_price_label.set_visible(False)
                        self.okx_guide.set_ydata([np.nan, np.nan])
                        self.okx_guide.set_visible(False)
                        self.okx_badge.set_text('')
                        self.okx_badge.set_visible(False)
                else:
                    current_values['okx'] = None
                    # Скрываем элементы OKX если нет данных или биржа отключена
                    self.okx_price_label.set_text('')
                    self.okx_price_label.set_visible(False)
                    self.okx_guide.set_ydata([np.nan, np.nan])
                    self.okx_guide.set_visible(False)
                    self.okx_badge.set_text('')
                    self.okx_badge.set_visible(False)
                
                if len(bitget_prices_np) > 0 and self.exchange_visibility.get('bitget', True):  # Показываем метку для Bitget если есть данные
                    current_bitget_val = float(bitget_prices_np[-1])
                    if not np.isnan(current_bitget_val):
                        current_values['bitget'] = current_bitget_val
                        self.bitget_price_label.set_text(f"Bitget {current_bitget_val:.8f}")
                        self.bitget_price_label.set_visible(True)
                        if y1 != y0:
                            bitget_rel = (current_bitget_val - y0) / (y1 - y0)
                        else:
                            bitget_rel = 0.5
                        self.bitget_price_label.set_position((1.01, bitget_rel))
                        # Обновляем направляющие для Bitget
                        self.bitget_guide.set_ydata([current_bitget_val, current_bitget_val])
                        self.bitget_guide.set_visible(True)
                        # Бейдж Bitget - всегда обновляем
                        self.bitget_badge.xy = (self.ax.get_xlim()[1], current_bitget_val)
                        self.bitget_badge.set_text(f"{current_bitget_val:.8f}")
                        self.bitget_badge.set_visible(True)
                    else:
                        current_values['bitget'] = None
                        # Скрываем элементы Bitget если нет валидных данных
                        self.bitget_price_label.set_text('')
                        self.bitget_price_label.set_visible(False)
                        self.bitget_guide.set_ydata([np.nan, np.nan])
                        self.bitget_guide.set_visible(False)
                        self.bitget_badge.set_text('')
                        self.bitget_badge.set_visible(False)
                else:
                    current_values['bitget'] = None
                    # Скрываем элементы Bitget если нет данных или биржа отключена
                    self.bitget_price_label.set_text('')
                    self.bitget_price_label.set_visible(False)
                    self.bitget_guide.set_ydata([np.nan, np.nan])
                    self.bitget_guide.set_visible(False)
                    self.bitget_badge.set_text('')
                    self.bitget_badge.set_visible(False)
                
                if len(gate_prices_np) > 0 and self.exchange_visibility.get('gate', True):
                    current_gate_val = float(gate_prices_np[-1])
                    if not np.isnan(current_gate_val) and current_gate_val > 0:
                        current_values['gate'] = current_gate_val
                        self.gate_price_label.set_text(f"Gate {current_gate_val:.8f}")
                        self.gate_price_label.set_visible(True)
                        if y1 != y0:
                            gate_rel = (current_gate_val - y0) / (y1 - y0)
                        else:
                            gate_rel = 0.5
                        self.gate_price_label.set_position((1.01, gate_rel))
                        self.gate_guide.set_ydata([current_gate_val, current_gate_val])
                        self.gate_guide.set_visible(True)
                        self.gate_badge.xy = (self.ax.get_xlim()[1], current_gate_val)
                        self.gate_badge.set_text(f"{current_gate_val:.8f}")
                        self.gate_badge.set_visible(True)
                    else:
                        current_values['gate'] = None
                        self.gate_price_label.set_text('')
                        self.gate_price_label.set_visible(False)
                        self.gate_guide.set_ydata([np.nan, np.nan])
                        self.gate_guide.set_visible(False)
                        self.gate_badge.set_text('')
                        self.gate_badge.set_visible(False)
                else:
                    current_values['gate'] = None
                    self.gate_price_label.set_text('')
                    self.gate_price_label.set_visible(False)
                    self.gate_guide.set_ydata([np.nan, np.nan])
                    self.gate_guide.set_visible(False)
                    self.gate_badge.set_text('')
                    self.gate_badge.set_visible(False)
                
                # Обновляем метку BingX если есть видимые и валидные данные
                if self.exchange_visibility.get('bingx', True) and len(bingx_prices_np) > 0 and np.any(~np.isnan(bingx_prices_np)):
                    current_bingx_val = bingx_prices_np[-1]
                    # Проверяем что значение валидно
                    if not np.isnan(current_bingx_val) and current_bingx_val > 0:
                        current_values['bingx'] = float(current_bingx_val)
                        self.bingx_price_label.set_text(f"{current_bingx_val:.8f}")
                        self.bingx_price_label.set_visible(True)
                        if y1 != y0:
                            bingx_rel = (current_bingx_val - y0) / (y1 - y0)
                        else:
                            bingx_rel = 0.5
                        self.bingx_price_label.set_position((1.01, bingx_rel))
                        self.bingx_guide.set_ydata([current_bingx_val, current_bingx_val])
                        self.bingx_guide.set_visible(True)
                        # Бейдж BingX - всегда обновляем
                        self.bingx_badge.xy = (self.ax.get_xlim()[1], current_bingx_val)
                        self.bingx_badge.set_text(f"{current_bingx_val:.8f}")
                        self.bingx_badge.set_visible(True)
                    else:
                        current_values['bingx'] = None
                        # Скрываем элементы BingX если нет валидных данных
                        self.bingx_price_label.set_text('')
                        self.bingx_price_label.set_visible(False)
                        self.bingx_guide.set_ydata([np.nan, np.nan])
                        self.bingx_guide.set_visible(False)
                        self.bingx_badge.set_text('')
                        self.bingx_badge.set_visible(False)
                else:
                    current_values['bingx'] = None
                    # Скрываем элементы BingX если нет данных или биржа отключена
                    self.bingx_price_label.set_text('')
                    self.bingx_price_label.set_visible(False)
                    self.bingx_guide.set_ydata([np.nan, np.nan])
                    self.bingx_guide.set_visible(False)
                    self.bingx_badge.set_text('')
                    self.bingx_badge.set_visible(False)
                
                if len(dex_prices_np) > 0 and self.exchange_visibility.get('dex', True):
                    current_dex_val = float(dex_prices_np[-1])
                    if not np.isnan(current_dex_val):
                        current_values['dex'] = current_dex_val
                        self.dex_price_label.set_text(f"DEX {current_dex_val:.8f}")
                        self.dex_price_label.set_visible(True)
                        if y1 != y0:
                            dex_rel = (current_dex_val - y0) / (y1 - y0)
                        else:
                            dex_rel = 0.5
                        self.dex_price_label.set_position((1.01, dex_rel))
                        self.dex_guide.set_ydata([current_dex_val, current_dex_val])
                        self.dex_guide.set_visible(True)
                        # Бейдж DEX - всегда обновляем
                        self.dex_badge.xy = (self.ax.get_xlim()[1], current_dex_val)
                        self.dex_badge.set_text(f"{current_dex_val:.8f}")
                        self.dex_badge.set_visible(True)
                    else:
                        current_values['dex'] = None
                        # Скрываем элементы DEX если нет валидных данных
                        self.dex_price_label.set_text('')
                        self.dex_price_label.set_visible(False)
                        self.dex_guide.set_ydata([np.nan, np.nan])
                        self.dex_guide.set_visible(False)
                        self.dex_badge.set_text('')
                        self.dex_badge.set_visible(False)
                else:
                    current_values['dex'] = None
                    # Скрываем элементы DEX если нет данных или биржа отключена
                    self.dex_price_label.set_text('')
                    self.dex_price_label.set_visible(False)
                    self.dex_guide.set_ydata([np.nan, np.nan])
                    self.dex_guide.set_visible(False)
                    self.dex_badge.set_text('')
                    self.dex_badge.set_visible(False)
                
                # Удалено обновление меток оси Y - оно создавало дублирующие ценники
                
            if self._window_drag_active and self._spread_pending_result:
                self._deferred_spread_result = self._spread_pending_result
                self._spread_pending_result = None
            elif not self._window_drag_active and self._spread_pending_result:
                self._apply_spread_result(self._spread_pending_result)
                self._spread_pending_result = None

            if not self._window_drag_active and frame % 2 == 0 and any(val is not None and val > 0 for val in current_values.values()):
                self._schedule_spread_compute(current_values)

            # Обновляем спред (реже для производительности)
            if False and frame % 2 == 0:  # Отключено: старый расчёт спредов
                spread_parts = []
                spread_table_data = []  # Данные для таблички со спредами
                max_spread = 0
                
                # MEXC vs DEX
                if (len(mexc_prices_np) > 0 and len(dex_prices_np) > 0 and 
                    self.exchange_visibility.get('mexc', True) and self.exchange_visibility.get('dex', True)):
                    current_mexc = mexc_prices_np[-1]
                    current_dex = dex_prices_np[-1]
                    if current_mexc > 0 and current_dex > 0:
                        mexc_dex_spread = ((current_dex - current_mexc) / current_mexc) * 100
                        spread_parts.append(f"M-D: {mexc_dex_spread:+.2f}%")
                        spread_table_data.append(('MEXC-DEX', mexc_dex_spread, '#00FF00'))  # Зеленый
                        max_spread = max(max_spread, abs(mexc_dex_spread))
                
                # Binance vs DEX (если есть данные Binance)
                if (len(binance_prices_np) > 0 and len(dex_prices_np) > 0 and 
                    self.exchange_visibility.get('binance', True) and self.exchange_visibility.get('dex', True)):
                    current_binance = binance_prices_np[-1]
                    current_dex = dex_prices_np[-1]
                    if not np.isnan(current_binance) and current_binance > 0 and current_dex > 0:
                        binance_dex_spread = ((current_dex - current_binance) / current_binance) * 100
                        spread_parts.append(f"B-D: {binance_dex_spread:+.2f}%")
                        spread_table_data.append(('BINANCE-DEX', binance_dex_spread, '#FFFF00'))  # Желтый
                        max_spread = max(max_spread, abs(binance_dex_spread))
                
                # MEXC vs Binance (если есть данные Binance)
                if (len(mexc_prices_np) > 0 and len(binance_prices_np) > 0 and 
                    self.exchange_visibility.get('mexc', True) and self.exchange_visibility.get('binance', True)):
                    current_mexc = mexc_prices_np[-1]
                    current_binance = binance_prices_np[-1]
                    if current_mexc > 0 and not np.isnan(current_binance) and current_binance > 0:
                        mexc_binance_spread = ((current_binance - current_mexc) / current_mexc) * 100
                        spread_parts.append(f"M-B: {mexc_binance_spread:+.2f}%")
                        spread_table_data.append(('MEXC-BINANCE', mexc_binance_spread, '#00FFFF'))  # Cyan
                        max_spread = max(max_spread, abs(mexc_binance_spread))
                
                # Bybit vs DEX (если есть данные Bybit)
                if (len(bybit_prices_np) > 0 and len(dex_prices_np) > 0 and 
                    self.exchange_visibility.get('bybit', True) and self.exchange_visibility.get('dex', True)):
                    current_bybit = bybit_prices_np[-1]
                    current_dex = dex_prices_np[-1]
                    if not np.isnan(current_bybit) and current_bybit > 0 and current_dex > 0:
                        bybit_dex_spread = ((current_dex - current_bybit) / current_bybit) * 100
                        spread_parts.append(f"By-D: {bybit_dex_spread:+.2f}%")
                        spread_table_data.append(('BYBIT-DEX', bybit_dex_spread, '#FF00FF'))  # Magenta
                        max_spread = max(max_spread, abs(bybit_dex_spread))
                
                # MEXC vs Bybit (если есть данные Bybit)
                if (len(mexc_prices_np) > 0 and len(bybit_prices_np) > 0 and 
                    self.exchange_visibility.get('mexc', True) and self.exchange_visibility.get('bybit', True)):
                    current_mexc = mexc_prices_np[-1]
                    current_bybit = bybit_prices_np[-1]
                    if current_mexc > 0 and not np.isnan(current_bybit) and current_bybit > 0:
                        mexc_bybit_spread = ((current_bybit - current_mexc) / current_mexc) * 100
                        spread_parts.append(f"M-By: {mexc_bybit_spread:+.2f}%")
                        spread_table_data.append(('MEXC-BYBIT', mexc_bybit_spread, '#FF8C00'))  # Orange
                        max_spread = max(max_spread, abs(mexc_bybit_spread))
                
                # Binance vs Bybit (если есть данные обеих бирж)
                if (len(binance_prices_np) > 0 and len(bybit_prices_np) > 0 and 
                    self.exchange_visibility.get('binance', True) and self.exchange_visibility.get('bybit', True)):
                    current_binance = binance_prices_np[-1]
                    current_bybit = bybit_prices_np[-1]
                    if not np.isnan(current_binance) and current_binance > 0 and not np.isnan(current_bybit) and current_bybit > 0:
                        binance_bybit_spread = ((current_bybit - current_binance) / current_binance) * 100
                        spread_parts.append(f"B-By: {binance_bybit_spread:+.2f}%")
                        spread_table_data.append(('BINANCE-BYBIT', binance_bybit_spread, '#FFA500'))  # Gold
                        max_spread = max(max_spread, abs(binance_bybit_spread))
                
                # OKX vs DEX (если есть данные OKX)
                if (len(okx_prices_np) > 0 and len(dex_prices_np) > 0 and 
                    self.exchange_visibility.get('okx', True) and self.exchange_visibility.get('dex', True)):
                    current_okx = okx_prices_np[-1]
                    current_dex = dex_prices_np[-1]
                    if not np.isnan(current_okx) and current_okx > 0 and current_dex > 0:
                        okx_dex_spread = ((current_dex - current_okx) / current_okx) * 100
                        spread_parts.append(f"O-D: {okx_dex_spread:+.2f}%")
                        spread_table_data.append(('OKX-DEX', okx_dex_spread, '#00BFFF'))  # Deep Sky Blue
                        max_spread = max(max_spread, abs(okx_dex_spread))
                
                # MEXC vs OKX (если есть данные OKX)
                if (len(mexc_prices_np) > 0 and len(okx_prices_np) > 0 and 
                    self.exchange_visibility.get('mexc', True) and self.exchange_visibility.get('okx', True)):
                    current_mexc = mexc_prices_np[-1]
                    current_okx = okx_prices_np[-1]
                    if current_mexc > 0 and not np.isnan(current_okx) and current_okx > 0:
                        mexc_okx_spread = ((current_okx - current_mexc) / current_mexc) * 100
                        spread_parts.append(f"M-O: {mexc_okx_spread:+.2f}%")
                        spread_table_data.append(('MEXC-OKX', mexc_okx_spread, '#32CD32'))  # Lime Green
                        max_spread = max(max_spread, abs(mexc_okx_spread))
                
                # Binance vs OKX (если есть данные обеих бирж)
                if (len(binance_prices_np) > 0 and len(okx_prices_np) > 0 and 
                    self.exchange_visibility.get('binance', True) and self.exchange_visibility.get('okx', True)):
                    current_binance = binance_prices_np[-1]
                    current_okx = okx_prices_np[-1]
                    if not np.isnan(current_binance) and current_binance > 0 and not np.isnan(current_okx) and current_okx > 0:
                        binance_okx_spread = ((current_okx - current_binance) / current_binance) * 100
                        spread_parts.append(f"B-O: {binance_okx_spread:+.2f}%")
                        spread_table_data.append(('BINANCE-OKX', binance_okx_spread, '#FFD700'))  # Gold
                        max_spread = max(max_spread, abs(binance_okx_spread))
                
                # Bybit vs OKX (если есть данные обеих бирж)
                if (len(bybit_prices_np) > 0 and len(okx_prices_np) > 0 and 
                    self.exchange_visibility.get('bybit', True) and self.exchange_visibility.get('okx', True)):
                    current_bybit = bybit_prices_np[-1]
                    current_okx = okx_prices_np[-1]
                    if not np.isnan(current_bybit) and current_bybit > 0 and not np.isnan(current_okx) and current_okx > 0:
                        bybit_okx_spread = ((current_okx - current_bybit) / current_bybit) * 100
                        spread_parts.append(f"By-O: {bybit_okx_spread:+.2f}%")
                        spread_table_data.append(('BYBIT-OKX', bybit_okx_spread, '#FF69B4'))  # Hot Pink
                        max_spread = max(max_spread, abs(bybit_okx_spread))
                
                # Bitget vs DEX (если есть данные Bitget)
                if (len(bitget_prices_np) > 0 and len(dex_prices_np) > 0 and 
                    self.exchange_visibility.get('bitget', True) and self.exchange_visibility.get('dex', True)):
                    current_bitget = bitget_prices_np[-1]
                    current_dex = dex_prices_np[-1]
                    if not np.isnan(current_bitget) and current_bitget > 0 and current_dex > 0:
                        bitget_dex_spread = ((current_dex - current_bitget) / current_bitget) * 100
                        spread_parts.append(f"Bg-D: {bitget_dex_spread:+.2f}%")
                        spread_table_data.append(('BITGET-DEX', bitget_dex_spread, '#FF1493'))  # Deep Pink
                        max_spread = max(max_spread, abs(bitget_dex_spread))
                
                # Gate vs DEX
                if (len(gate_prices_np) > 0 and len(dex_prices_np) > 0 and 
                    self.exchange_visibility.get('gate', True) and self.exchange_visibility.get('dex', True)):
                    current_gate = gate_prices_np[-1]
                    current_dex = dex_prices_np[-1]
                    if not np.isnan(current_gate) and current_gate > 0 and current_dex > 0:
                        gate_dex_spread = ((current_dex - current_gate) / current_gate) * 100
                        spread_parts.append(f"G-D: {gate_dex_spread:+.2f}%")
                        spread_table_data.append(('GATE-DEX', gate_dex_spread, '#FF7F50'))  # Coral
                        max_spread = max(max_spread, abs(gate_dex_spread))

                # BingX vs DEX
                if (len(bingx_prices_np) > 0 and len(dex_prices_np) > 0 and 
                    self.exchange_visibility.get('bingx', True) and self.exchange_visibility.get('dex', True)):
                    current_bingx = bingx_prices_np[-1]
                    current_dex = dex_prices_np[-1]
                    if not np.isnan(current_bingx) and current_bingx > 0 and current_dex > 0:
                        bingx_dex_spread = ((current_dex - current_bingx) / current_bingx) * 100
                        spread_parts.append(f"Bx-D: {bingx_dex_spread:+.2f}%")
                        spread_table_data.append(('BINGX-DEX', bingx_dex_spread, '#FF00FF'))  # Magenta
                        max_spread = max(max_spread, abs(bingx_dex_spread))
                
                # MEXC vs Bitget (если есть данные Bitget)
                if (len(mexc_prices_np) > 0 and len(bitget_prices_np) > 0 and 
                    self.exchange_visibility.get('mexc', True) and self.exchange_visibility.get('bitget', True)):
                    current_mexc = mexc_prices_np[-1]
                    current_bitget = bitget_prices_np[-1]
                    if current_mexc > 0 and not np.isnan(current_bitget) and current_bitget > 0:
                        mexc_bitget_spread = ((current_bitget - current_mexc) / current_mexc) * 100
                        spread_parts.append(f"M-Bg: {mexc_bitget_spread:+.2f}%")
                        spread_table_data.append(('MEXC-BITGET', mexc_bitget_spread, '#9370DB'))  # Medium Purple
                        max_spread = max(max_spread, abs(mexc_bitget_spread))
                
                # MEXC vs Gate
                if (len(mexc_prices_np) > 0 and len(gate_prices_np) > 0 and 
                    self.exchange_visibility.get('mexc', True) and self.exchange_visibility.get('gate', True)):
                    current_mexc = mexc_prices_np[-1]
                    current_gate = gate_prices_np[-1]
                    if current_mexc > 0 and not np.isnan(current_gate) and current_gate > 0:
                        mexc_gate_spread = ((current_gate - current_mexc) / current_mexc) * 100
                        spread_parts.append(f"M-G: {mexc_gate_spread:+.2f}%")
                        spread_table_data.append(('MEXC-GATE', mexc_gate_spread, '#FF7F50'))
                        max_spread = max(max_spread, abs(mexc_gate_spread))

                # MEXC vs BingX
                if (len(mexc_prices_np) > 0 and len(bingx_prices_np) > 0 and 
                    self.exchange_visibility.get('mexc', True) and self.exchange_visibility.get('bingx', True)):
                    current_mexc = mexc_prices_np[-1]
                    current_bingx = bingx_prices_np[-1]
                    if current_mexc > 0 and not np.isnan(current_bingx) and current_bingx > 0:
                        mexc_bingx_spread = ((current_bingx - current_mexc) / current_mexc) * 100
                        spread_parts.append(f"M-Bx: {mexc_bingx_spread:+.2f}%")
                        spread_table_data.append(('MEXC-BINGX', mexc_bingx_spread, '#DA70D6'))  # Orchid
                        max_spread = max(max_spread, abs(mexc_bingx_spread))
                
                # Binance vs Bitget (если есть данные обеих бирж)
                if (len(binance_prices_np) > 0 and len(bitget_prices_np) > 0 and 
                    self.exchange_visibility.get('binance', True) and self.exchange_visibility.get('bitget', True)):
                    current_binance = binance_prices_np[-1]
                    current_bitget = bitget_prices_np[-1]
                    if not np.isnan(current_binance) and current_binance > 0 and not np.isnan(current_bitget) and current_bitget > 0:
                        binance_bitget_spread = ((current_bitget - current_binance) / current_binance) * 100
                        spread_parts.append(f"B-Bg: {binance_bitget_spread:+.2f}%")
                        spread_table_data.append(('BINANCE-BITGET', binance_bitget_spread, '#20B2AA'))  # Light Sea Green
                        max_spread = max(max_spread, abs(binance_bitget_spread))
                
                # Binance vs Gate
                if (len(binance_prices_np) > 0 and len(gate_prices_np) > 0 and 
                    self.exchange_visibility.get('binance', True) and self.exchange_visibility.get('gate', True)):
                    current_binance = binance_prices_np[-1]
                    current_gate = gate_prices_np[-1]
                    if not np.isnan(current_binance) and current_binance > 0 and not np.isnan(current_gate) and current_gate > 0:
                        binance_gate_spread = ((current_gate - current_binance) / current_binance) * 100
                        spread_parts.append(f"B-G: {binance_gate_spread:+.2f}%")
                        spread_table_data.append(('BINANCE-GATE', binance_gate_spread, '#FF7F50'))
                        max_spread = max(max_spread, abs(binance_gate_spread))

                # Binance vs BingX
                if (len(binance_prices_np) > 0 and len(bingx_prices_np) > 0 and 
                    self.exchange_visibility.get('binance', True) and self.exchange_visibility.get('bingx', True)):
                    current_binance = binance_prices_np[-1]
                    current_bingx = bingx_prices_np[-1]
                    if not np.isnan(current_binance) and current_binance > 0 and not np.isnan(current_bingx) and current_bingx > 0:
                        binance_bingx_spread = ((current_bingx - current_binance) / current_binance) * 100
                        spread_parts.append(f"B-Bx: {binance_bingx_spread:+.2f}%")
                        spread_table_data.append(('BINANCE-BINGX', binance_bingx_spread, '#FF00FF'))  # Use Magenta
                        max_spread = max(max_spread, abs(binance_bingx_spread))
                
                # Bybit vs Bitget (если есть данные обеих бирж)
                if (len(bybit_prices_np) > 0 and len(bitget_prices_np) > 0 and 
                    self.exchange_visibility.get('bybit', True) and self.exchange_visibility.get('bitget', True)):
                    current_bybit = bybit_prices_np[-1]
                    current_bitget = bitget_prices_np[-1]
                    if not np.isnan(current_bybit) and current_bybit > 0 and not np.isnan(current_bitget) and current_bitget > 0:
                        bybit_bitget_spread = ((current_bitget - current_bybit) / current_bybit) * 100
                        spread_parts.append(f"By-Bg: {bybit_bitget_spread:+.2f}%")
                        spread_table_data.append(('BYBIT-BITGET', bybit_bitget_spread, '#FF6347'))  # Tomato
                        max_spread = max(max_spread, abs(bybit_bitget_spread))
                
                # Bybit vs Gate
                if (len(bybit_prices_np) > 0 and len(gate_prices_np) > 0 and 
                    self.exchange_visibility.get('bybit', True) and self.exchange_visibility.get('gate', True)):
                    current_bybit = bybit_prices_np[-1]
                    current_gate = gate_prices_np[-1]
                    if not np.isnan(current_bybit) and current_bybit > 0 and not np.isnan(current_gate) and current_gate > 0:
                        bybit_gate_spread = ((current_gate - current_bybit) / current_bybit) * 100
                        spread_parts.append(f"By-G: {bybit_gate_spread:+.2f}%")
                        spread_table_data.append(('BYBIT-GATE', bybit_gate_spread, '#FF7F50'))
                        max_spread = max(max_spread, abs(bybit_gate_spread))

                # Bybit vs BingX
                if (len(bybit_prices_np) > 0 and len(bingx_prices_np) > 0 and 
                    self.exchange_visibility.get('bybit', True) and self.exchange_visibility.get('bingx', True)):
                    current_bybit = bybit_prices_np[-1]
                    current_bingx = bingx_prices_np[-1]
                    if not np.isnan(current_bybit) and current_bybit > 0 and not np.isnan(current_bingx) and current_bingx > 0:
                        bybit_bingx_spread = ((current_bingx - current_bybit) / current_bybit) * 100
                        spread_parts.append(f"By-Bx: {bybit_bingx_spread:+.2f}%")
                        spread_table_data.append(('BYBIT-BINGX', bybit_bingx_spread, '#BA55D3'))  # Medium Orchid
                        max_spread = max(max_spread, abs(bybit_bingx_spread))
                
                # OKX vs Bitget (если есть данные обеих бирж)
                if (len(okx_prices_np) > 0 and len(bitget_prices_np) > 0 and 
                    self.exchange_visibility.get('okx', True) and self.exchange_visibility.get('bitget', True)):
                    current_okx = okx_prices_np[-1]
                    current_bitget = bitget_prices_np[-1]
                    if not np.isnan(current_okx) and current_okx > 0 and not np.isnan(current_bitget) and current_bitget > 0:
                        okx_bitget_spread = ((current_bitget - current_okx) / current_okx) * 100
                        spread_parts.append(f"O-Bg: {okx_bitget_spread:+.2f}%")
                        spread_table_data.append(('OKX-BITGET', okx_bitget_spread, '#87CEEB'))  # Sky Blue
                        max_spread = max(max_spread, abs(okx_bitget_spread))
                
                # OKX vs Gate
                if (len(okx_prices_np) > 0 and len(gate_prices_np) > 0 and 
                    self.exchange_visibility.get('okx', True) and self.exchange_visibility.get('gate', True)):
                    current_okx = okx_prices_np[-1]
                    current_gate = gate_prices_np[-1]
                    if not np.isnan(current_okx) and current_okx > 0 and not np.isnan(current_gate) and current_gate > 0:
                        okx_gate_spread = ((current_gate - current_okx) / current_okx) * 100
                        spread_parts.append(f"O-G: {okx_gate_spread:+.2f}%")
                        spread_table_data.append(('OKX-GATE', okx_gate_spread, '#FF7F50'))
                        max_spread = max(max_spread, abs(okx_gate_spread))

                # OKX vs BingX
                if (len(okx_prices_np) > 0 and len(bingx_prices_np) > 0 and 
                    self.exchange_visibility.get('okx', True) and self.exchange_visibility.get('bingx', True)):
                    current_okx = okx_prices_np[-1]
                    current_bingx = bingx_prices_np[-1]
                    if not np.isnan(current_okx) and current_okx > 0 and not np.isnan(current_bingx) and current_bingx > 0:
                        okx_bingx_spread = ((current_bingx - current_okx) / current_okx) * 100
                        spread_parts.append(f"O-Bx: {okx_bingx_spread:+.2f}%")
                        spread_table_data.append(('OKX-BINGX', okx_bingx_spread, '#FF00FF'))  # Magenta
                        max_spread = max(max_spread, abs(okx_bingx_spread))
                
                if spread_parts:
                    self.current_spread = max_spread  # Сохраняем для ползунка яркости
                    
                    # Обновляем табличку со спредами (каждая биржа своим цветом)
                    if spread_table_data:
                        # Сначала скрываем все элементы
                        for text_elem1, text_elem2 in self.spread_table_texts:
                            text_elem1.set_visible(False)
                            text_elem2.set_visible(False)
                        
                        # Обновляем текстовые элементы для каждой пары
                        for i, (pair_name, spread_val, color) in enumerate(spread_table_data[:15]):  # Максимум 15
                            # Разделяем pair_name на две биржи (например "MEXC-DEX" -> ["MEXC", "DEX"])
                            exchanges = pair_name.split('-')
                            if len(exchanges) == 2:
                                exchange1, exchange2 = exchanges
                                
                                # Получаем цвета для каждой биржи
                                color1 = self.exchange_colors.get(exchange1, '#FFFFFF')
                                color2 = self.exchange_colors.get(exchange2, '#FFFFFF')
                                
                                # Создаем полную строку для определения ширины первой биржи
                                full_text = f"{exchange1}-{exchange2}: {spread_val:+.2f}%"
                                
                                # Увеличенный вертикальный отступ между строками (снизу вверх)
                                y_position = 0.02 + (i * self.spread_table_vertical_spacing)
                                
                                # Первый элемент: название первой биржи
                                self.spread_table_texts[i][0].set_text(exchange1)
                                self.spread_table_texts[i][0].set_color(color1)
                                self.spread_table_texts[i][0].set_position((0.02, y_position))
                                self.spread_table_texts[i][0].set_visible(True)
                                
                                # Второй элемент: дефис + вторая биржа + значение
                                # Используем настраиваемый множитель для горизонтального отступа
                                # В моноширинном шрифте каждый символ ~0.0095 в normalized coordinates для размера 9
                                char_width = 0.0095
                                x_offset = 0.02 + (self.spread_table_h_offset_multiplier * char_width)
                                
                                self.spread_table_texts[i][1].set_position((x_offset, y_position))
                                self.spread_table_texts[i][1].set_text(f"-{exchange2}: {spread_val:+.2f}%")
                                self.spread_table_texts[i][1].set_color(color2)
                                self.spread_table_texts[i][1].set_visible(True)
                    else:
                        # Скрываем все элементы
                        for text_elem1, text_elem2 in self.spread_table_texts:
                            text_elem1.set_visible(False)
                            text_elem2.set_visible(False)
            elif False and frame % 10 == 0:  # Обновляем сообщение ожидания реже
                # Скрываем все элементы таблички спредов
                for text_elem1, text_elem2 in self.spread_table_texts:
                    text_elem1.set_visible(False)
                    text_elem2.set_visible(False)
        
        # Возвращаем объекты для анимации (без blit)
        self.data_dirty = False
        self._full_refresh_pending = False
        self._pending_data_points = 0
        return self.line_mexc, self.line_binance, self.line_bybit, self.line_okx, self.line_bitget, self.line_gate, self.line_bingx, self.line_dex
    
    def start(self, token_address, token_symbol, background_monitor=None):
        """Запуск графика"""
        logger.info(f"Starting hybrid chart for {token_symbol}...")
        
        # Сохраняем параметры для обновления из фонового мониторинга
        self.token_symbol = token_symbol
        self.background_monitor = background_monitor
        self.current_token_address = token_address
        
        # Обновляем заголовок с названием токена, сохраняя текущий размер шрифта
        current_fontsize = self.ax.title.get_fontsize()
        self.ax.set_title(f'{token_symbol}/USDT', color='white', fontsize=current_fontsize, fontweight='bold', pad=20)
        
        # Подключаемся к MEXC первым, остальные биржи пока отключены для поиска задержки
        if self.exchange_visibility.get('mexc', True):
            self.connect_mexc(token_symbol)
        # TODO: вернуть остальные биржи после устранения задержки
        
        # Загружаем историю данных если доступна
        if background_monitor:
            history = background_monitor.get_history(token_symbol)
            if history['times']:
                logger.info(f"Loading {len(history['times'])} historical data points for {token_symbol}")
                # Конвертируем временные метки в datetime объекты
                from datetime import datetime
                self.times = [datetime.fromtimestamp(t) for t in history['times']]
                self.time_nums = [mdates.date2num(dt) for dt in self.times]
                
                # Загружаем все данные с сохранением синхронизации (заменяем None на последние известные значения)
                self.mexc_prices = []
                self.binance_prices = []
                self.bybit_prices = []
                self.okx_prices = []
                self.bitget_prices = []
                self.gate_prices = []
                self.bingx_prices = []
                self.dex_prices = []
                
                last_mexc = None
                last_binance = None
                last_bybit = None
                last_okx = None
                last_bitget = None
                last_gate = None
                last_bingx = None
                last_dex = None
                
                # Получаем историю Bybit, OKX, Bitget и BingX если доступна
                bybit_history = history.get('bybit_prices', [])
                okx_history = history.get('okx_prices', [])
                bitget_history = history.get('bitget_prices', [])
                gate_history = history.get('gate_prices', [])
                bingx_history = history.get('bingx_prices', [])
                
                for i, (mexc_p, binance_p, dex_p) in enumerate(zip(history['mexc_prices'], history['binance_prices'], history['dex_prices'])):
                    # Получаем Bybit, OKX, Bitget, Gate и BingX цены для этого индекса
                    bybit_p = bybit_history[i] if i < len(bybit_history) else None
                    okx_p = okx_history[i] if i < len(okx_history) else None
                    bitget_p = bitget_history[i] if i < len(bitget_history) else None
                    gate_p = gate_history[i] if i < len(gate_history) else None
                    bingx_p = bingx_history[i] if i < len(bingx_history) else None
                    
                    # Обновляем последние известные значения
                    if mexc_p is not None:
                        last_mexc = mexc_p
                    if binance_p is not None:
                        last_binance = binance_p
                    if bybit_p is not None:
                        last_bybit = bybit_p
                    if okx_p is not None:
                        last_okx = okx_p
                    if bitget_p is not None:
                        last_bitget = bitget_p
                    if gate_p is not None:
                        last_gate = gate_p
                    if bingx_p is not None:
                        last_bingx = bingx_p
                    if dex_p is not None:
                        last_dex = dex_p
                    
                    # Добавляем данные (используем последние известные значения вместо None)
                    self.mexc_prices.append(last_mexc)
                    self.binance_prices.append(last_binance)
                    self.bybit_prices.append(last_bybit)
                    self.okx_prices.append(last_okx)
                    self.bitget_prices.append(last_bitget)
                    self.gate_prices.append(last_gate)
                    self.bingx_prices.append(last_bingx)
                    self.dex_prices.append(last_dex)
                
                # Устанавливаем текущие цены
                self.mexc_price = last_mexc
                self.binance_price = last_binance
                self.bybit_price = last_bybit
                self.okx_price = last_okx
                self.bitget_price = last_bitget
                self.gate_price = last_gate
                self.bingx_price = last_bingx
                self.dex_price = last_dex

                # Обновляем кеш последних значений и помечаем все биржи как изменившиеся
                self._last_known_prices.update({
                    'mexc': self.mexc_price,
                    'binance': self.binance_price,
                    'bybit': self.bybit_price,
                    'okx': self.okx_price,
                    'bitget': self.bitget_price,
                    'gate': self.gate_price,
                    'bingx': self.bingx_price,
                    'dex': self.dex_price
                })
                now_ts = time.time()
                for exchange, value in self._last_known_prices.items():
                    if value is not None and not (isinstance(value, float) and np.isnan(value)):
                        self._changed_exchanges.add(exchange)
                        self._exchange_last_update[exchange] = now_ts
                if self._changed_exchanges:
                    self.data_dirty = True
        # Подключаемся к DEX только если биржа видима
        if self.exchange_visibility.get('dex', True):
            # Пытаемся угадать подсказку сети по символу для EVM: если RAIL/DUSK и т.п., укажите явно в tokens.json (chain)
            chain_hint = None
            if hasattr(self, 'current_chain_hint'):
                chain_hint = self.current_chain_hint
            self.connect_dex(token_address, chain_hint=chain_hint)
        
        # Запускаем анимацию с настраиваемой скоростью (как в старой версии)
        animation_interval = getattr(self, 'animation_interval', 30)  # 30мс по умолчанию (33 FPS как в старой версии)
        self.ani = animation.FuncAnimation(self.fig, self.animate, interval=animation_interval, blit=False, cache_frame_data=False)
        
        logger.info("Hybrid chart started")
        
        # Если это GUI, не показываем plt.show()
        if self.parent_window is None:
            plt.show()
    
    def stop(self):
        """Остановка графика"""
        logger.info("Stopping hybrid chart...")
        self.running = False
        
        self._reset_bingx_restart_state()
        self._reset_bitget_restart_state()

        # Останавливаем WebSocket соединения
        if self.ws_mexc:
            try:
                self.ws_mexc.close()
                logger.debug("MEXC WebSocket closed")
            except Exception as e:
                logger.error(f"Error closing MEXC WebSocket: {e}")
            finally:
                self.ws_mexc = None
        
        if self.ws_binance:
            try:
                self.ws_binance.close()
                logger.debug("Binance WebSocket closed")
            except Exception as e:
                logger.error(f"Error closing Binance WebSocket: {e}")
            finally:
                self.ws_binance = None
        
        if self.ws_bybit:
            try:
                self.ws_bybit.close()
                logger.debug("Bybit WebSocket closed")
            except Exception as e:
                logger.error(f"Error closing Bybit WebSocket: {e}")
            finally:
                self.ws_bybit = None
        
        if self.ws_okx:
            try:
                self.ws_okx.close()
                logger.debug("OKX WebSocket closed")
            except Exception as e:
                logger.error(f"Error closing OKX WebSocket: {e}")
            finally:
                self.ws_okx = None
        
        # Закрываем Bitget WebSocket
        if self.ws_bitget:
            try:
                self.ws_bitget.close()
                logger.debug("Bitget WebSocket closed")
            except Exception as e:
                logger.error(f"Error closing Bitget WebSocket: {e}")
            finally:
                self.ws_bitget = None
        
        if self.ws_gate:
            try:
                self.ws_gate.close()
                logger.debug("Gate WebSocket closed")
            except Exception as e:
                logger.error(f"Error closing Gate WebSocket: {e}")
            finally:
                self.ws_gate = None

        if self.ws_bingx:
            try:
                self.ws_bingx.close()
                logger.debug("BingX WebSocket closed")
            except Exception as e:
                logger.error(f"Error closing BingX WebSocket: {e}")
            finally:
                self.ws_bingx = None
        
        try:
            self.spread_executor.shutdown(wait=False)
        except Exception:
            pass
        
        # Останавливаем анимацию
        try:
            if hasattr(self, 'ani') and self.ani:
                self.ani.event_source.stop()
                self.ani = None
                logger.info("Animation stopped")
        except Exception as e:
            logger.error(f"Error stopping animation: {e}")
        
        # Останавливаем все потоки
        try:
            import threading
            for thread in threading.enumerate():
                if thread != threading.current_thread() and hasattr(thread, 'name') and 'chart' in thread.name.lower():
                    logger.info(f"Stopping thread: {thread.name}")
        except Exception as e:
            logger.error(f"Error stopping threads: {e}")
        
        # Очищаем данные
        self.times.clear()
        self.time_nums.clear()
        self.mexc_prices.clear()
        self.binance_prices.clear()
        self.bybit_prices.clear()
        self.okx_prices.clear()
        self.bitget_prices.clear()
        self.gate_prices.clear()
        self.bingx_prices.clear()
        self.dex_prices.clear()
        self.mexc_price = None
        self.binance_price = None
        self.bybit_price = None
        self.okx_price = None
        self.bitget_price = None
        self.dex_price = None
        self.binance_connected = False
        self.bybit_connected = False
        self.okx_connected = False
        self.bitget_connected = False
        
        logger.info("Hybrid chart stopped")


