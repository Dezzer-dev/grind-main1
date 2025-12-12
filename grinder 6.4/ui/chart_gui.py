import websocket
import json
import threading
import time
import matplotlib.pyplot as plt
import matplotlib.animation as animation
from datetime import datetime
import numpy as np
import logging
import requests
from bs4 import BeautifulSoup
import re
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, filedialog
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
import os
import queue
import pyperclip
import sys
import subprocess
import math
import itertools
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Optional

from utils.helpers import enable_dark_title_bar
from charts.hybrid_chart import HybridChart
from monitors.background_monitor_enhanced import EnhancedBackgroundMonitor as BackgroundMonitor
from ui.dialogs import TokenDialog, BlacklistDialog, MonitorSettingsDialog
from config.settings import *

logger = logging.getLogger(__name__)

# Toggleable logger for click debugging
CLICK_LOGGER_ENABLED = os.environ.get("CLICK_LOG_DEBUG", "0") == "1"
click_logger = logging.getLogger('click_debug')

if CLICK_LOGGER_ENABLED:
    def _configure_click_logger() -> None:
        click_handler = logging.FileHandler('logs/click_debug.log', mode='w', encoding='utf-8')
        click_handler.setLevel(logging.DEBUG)
        click_formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
        click_handler.setFormatter(click_formatter)
        # Очищаем существующие обработчики чтобы не добавлять дубликаты
        click_logger.handlers.clear()
        click_logger.addHandler(click_handler)
        click_logger.setLevel(logging.DEBUG)
        click_logger.propagate = False

    _configure_click_logger()
else:
    click_logger.handlers.clear()
    click_logger.addHandler(logging.NullHandler())
    click_logger.setLevel(logging.WARNING)
    click_logger.propagate = False

PERF_LOG_ENABLED = os.environ.get("PERF_LOG_ENABLED", "0") == "1"
PERF_LOG_THRESHOLD = float(os.environ.get("PERF_LOG_THRESHOLD", "0.25"))
perf_logger = logging.getLogger('perf_monitor')

if PERF_LOG_ENABLED:
    os.makedirs('logs', exist_ok=True)
    perf_logger.handlers.clear()
    file_handler = logging.FileHandler('logs/perf.log', mode='w', encoding='utf-8')
    file_handler.setLevel(logging.INFO)
    stream_handler = logging.StreamHandler()
    stream_handler.setLevel(logging.INFO)
    formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
    file_handler.setFormatter(formatter)
    stream_handler.setFormatter(formatter)
    perf_logger.addHandler(file_handler)
    perf_logger.addHandler(stream_handler)
    perf_logger.setLevel(logging.INFO)
    perf_logger.propagate = False
else:
    perf_logger.handlers.clear()
    perf_logger.addHandler(logging.NullHandler())
    perf_logger.setLevel(logging.CRITICAL)
    perf_logger.propagate = False


def log_perf_event(event_name, duration, threshold=None, **kwargs):
    if not PERF_LOG_ENABLED:
        return
    if threshold is None:
        threshold = PERF_LOG_THRESHOLD
    if duration < threshold:
        return

    parts = []
    for key, value in kwargs.items():
        if value is None:
            continue
        if isinstance(value, float):
            parts.append(f"{key}={value:.3f}")
        else:
            parts.append(f"{key}={value}")

    extras = " | " + ", ".join(parts) if parts else ""
    perf_logger.warning(f"{event_name}: {duration:.3f}s{extras}")


class ChartGUI:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Hybrid Price Chart (MEXC Futures + OKX)")
        self.root.geometry("1500x700")
        self.root.configure(bg='#000000')
        # Тёмная шапка окна (Windows)
        enable_dark_title_bar(self.root)
        
        # Список активных графиков
        self.charts = []
        self.spread_charts = []  # Список активных Spread History Charts
        self._double_click_handled = False  # Флаг для обработки двойного клика
        self.open_chart_count = 0  # Счетчик открытых окон графиков
        self.charts_always_on_top = True  # Флаг для окон поверх всех
        self.spread_charts_always_on_top = True  # Флаг для Spread Charts поверх всех

        # Комбобокс выбора токена больше не используется в основном окне
        self.token_combobox = None
        
        # Таймер для отложенного автосохранения (debounce)
        self.auto_save_timer = None
        
        # Кеши и метаданные для быстрого обновления таблицы
        self._token_lookup = {}
        self._token_row_cache = {}
        self._visibility_signature = None
        self._current_filters = None
        self._exchange_pairs = []

        # Коды для отображения бирж и предрасчёт комбинаций
        self._exchange_code_map = {
            'mexc': 'M',
            'binance': 'B',
            'bybit': 'By',
            'okx': 'O',
            'bitget': 'Bg',
            'gate': 'G',
            'bingx': 'Bx',
            'dex': 'D'
        }
        self._exchange_display_names = {
            'mexc': 'MEXC',
            'binance': 'Binance',
            'bybit': 'Bybit',
            'okx': 'OKX',
            'bitget': 'Bitget',
            'gate': 'Gate',
            'bingx': 'BingX',
            'dex': 'DEX'
        }
        self._base_exchange_pairs = [
            ('mexc', 'dex'),
            ('binance', 'dex'),
            ('bybit', 'dex'),
            ('mexc', 'binance'),
            ('mexc', 'bybit'),
            ('binance', 'bybit'),
            ('okx', 'dex'),
            ('bitget', 'dex'),
            ('gate', 'dex'),
            ('bingx', 'dex'),
            ('mexc', 'okx'),
            ('binance', 'okx'),
            ('bybit', 'okx'),
            ('mexc', 'bitget'),
            ('mexc', 'gate'),
            ('mexc', 'bingx'),
            ('binance', 'bitget'),
            ('binance', 'gate'),
            ('binance', 'bingx'),
            ('bybit', 'bitget'),
            ('bybit', 'gate'),
            ('bybit', 'bingx'),
            ('okx', 'bitget'),
            ('okx', 'gate'),
            ('okx', 'bingx'),
            ('bitget', 'gate'),
            ('gate', 'bingx')
        ]
        
        # Путь к текущему JSON файлу с токенами
        self.current_json_file = 'all_futures_new_format.json'  # По умолчанию используем all_futures_new_format.json
        
        # Загружаем токены из JSON
        self.tokens_data = self.load_tokens()
        self._rebuild_token_lookup()
        
        # Инициализируем фоновый мониторинг
        self.background_monitor = BackgroundMonitor(self)
        
        # Отслеживание отправленных алертов для предотвращения спама
        self.sent_alerts = set()  # Множество уже отправленных алертов
        
        # Обработчик закрытия окна
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)
        
        # Применяем тёмную тему для ttk
        self.setup_theme()
        
        # Состояние видимости бирж (по умолчанию все видимы)
        self.exchange_visibility = {
            'mexc': tk.BooleanVar(value=True),
            'binance': tk.BooleanVar(value=True),
            'bybit': tk.BooleanVar(value=True),
            'okx': tk.BooleanVar(value=True),
            'bitget': tk.BooleanVar(value=True),
            'gate': tk.BooleanVar(value=True),
            'bingx': tk.BooleanVar(value=True),
            'dex': tk.BooleanVar(value=True)
        }
        
        # Привязываем обработчики изменения состояния
        for exchange, var in self.exchange_visibility.items():
            var.trace_add('write', lambda *args: self.on_exchange_visibility_changed())

        # Предрасчёт пар бирж для текущей видимости
        self._update_exchange_pairs(self.get_exchange_visibility())
        
        # Фильтры для таблицы спредов
        self.show_only_with_spread = tk.BooleanVar(value=True)  # По умолчанию показывать только со спредом
        self.include_hidden_exchange_tokens = tk.BooleanVar(value=True)  # Показывать токены с ценами на скрытых биржах
        self.min_spread_filter = tk.DoubleVar(value=0.5)  # Минимальный спред для отображения (0.5%)
        self.max_rows_display = tk.IntVar(value=200)  # Максимум строк в таблице
        self.search_filter = tk.StringVar(value="")  # Поиск по имени токена
        
        # Параметры обновлений таблицы/очереди
        self.last_table_update = 0
        self.min_update_delay = 0.0  # УБРАНО: обновляем сразу при получении данных (event-driven)
        self.pending_table_update = False  # Флаг отложенного обновления
        self.pending_updates = set()  # Токены, ожидающие обновления
        self.update_scheduled = False  # Флаг запланированного обновления
        self.queue_poll_interval = 60  # миллисекунд между проверками очереди
        self.table_refresh_interval = 0.0  # обновляем таблицу сразу при получении данных
        self.table_executor = ThreadPoolExecutor(max_workers=1)
        self.table_update_in_progress = False
        self.table_update_pending = False
        self._latest_table_state = None
        self.rendered_rows = {}
        self.current_row_order = []
        self.spread_colors_loaded = False
        self._table_pending_ops = None
        self._table_pending_index = 0
        self._table_pending_alerts = []
        self._table_pending_total_tokens = 0
        self._table_pending_selected_token = None
        self._table_pending_state = None
        self._table_pending_rows_count = 0
        self._table_desired_order = []
        self._table_apply_start = 0.0
        
        # Настройки и состояния внешних PyQtGraph графиков
        self.use_external_chart = bool(globals().get('USE_EXTERNAL_CHART', True))
        self.chart_processes = {}
        self._chart_update_queue = queue.Queue()
        self.chart_live_prices: Dict[str, Dict[str, float]] = {}
        self._chart_stream_locks: Dict[str, threading.Lock] = {}
        self.chart_direct_streams: Dict[str, "DirectMexcStream"] = {}
        self._chart_exchange_order = ['mexc', 'binance', 'bybit', 'okx', 'bitget', 'gate', 'bingx', 'dex']
        self._chart_history_limit = 600
        self.root.after(10, self._flush_chart_updates)
        
        self.setup_ui()
        
        # Запускаем фоновый мониторинг автоматически
        self.background_monitor.start_monitoring()
        logger.info("Background monitoring started automatically on startup")
        
        # Запускаем обработку очереди мониторинга
        self.process_monitor_queue()
    
    def load_tokens(self):
        """Загрузка токенов из JSON файла"""
        try:
            if os.path.exists(self.current_json_file):
                with open(self.current_json_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    return data.get('tokens', [])
            else:
                # Создаем файл по умолчанию
                default_tokens = {
                    "tokens": [
                        {
                            "name": "BNBHOLDER",
                            "address": "0x44440f83419de123d7d411187adb9962db017d03",
                            "chain": "BSC",
                            "description": "BNB Holder Token"
                        },
                        {
                            "name": "STREAMER",
                            "address": "3arUrpH3nzaRJbbpVgY42dcqSq9A5BFgUxKozZ4npump",
                            "chain": "Solana",
                            "description": "Streamer Token"
                        }
                    ]
                }
                with open(self.current_json_file, 'w', encoding='utf-8') as f:
                    json.dump(default_tokens, f, indent=2, ensure_ascii=False)
                return default_tokens['tokens']
        except Exception as e:
            logger.error(f"Error loading tokens: {e}")
            return []
    
    def save_tokens(self):
        """Сохранение токенов в JSON файл"""
        try:
            data = {"tokens": self.tokens_data}
            with open(self.current_json_file, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.error(f"Error saving tokens: {e}")
            messagebox.showerror("Error", f"Failed to save tokens: {str(e)}")
    
    def select_json_file(self):
        """Выбор JSON файла с токенами"""
        try:
            # Открываем диалог выбора файла
            file_path = filedialog.askopenfilename(
                title="Выберите JSON файл с токенами",
                filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
                initialdir=os.getcwd()
            )
            
            if file_path:
                # Проверяем, что файл можно прочитать
                try:
                    with open(file_path, 'r', encoding='utf-8') as f:
                        data = json.load(f)
                        if 'tokens' not in data:
                            messagebox.showerror("Ошибка", "Выбранный файл не содержит поле 'tokens'!")
                            return
                except json.JSONDecodeError:
                    messagebox.showerror("Ошибка", "Выбранный файл не является корректным JSON!")
                    return
                except Exception as e:
                    messagebox.showerror("Ошибка", f"Не удалось прочитать файл: {str(e)}")
                    return
                
                # Сохраняем путь и перезагружаем токены
                self.current_json_file = file_path
                self.tokens_data = self.load_tokens()
                self._rebuild_token_lookup()
                self._token_row_cache.clear()
                self.update_token_combobox()
                
                # Перезапускаем мониторинг с новым списком токенов
                if self.background_monitor.running:
                    logger.info("Restarting background monitor with new token file...")
                    self.background_monitor.stop_monitoring()
                    time.sleep(0.5)  # Даем время на остановку
                    self.background_monitor.start_monitoring()
                    logger.info("Background monitor restarted with new tokens")
                
                # Обновляем таблицу спредов
                if hasattr(self, 'spread_tree'):
                    self.refresh_spread_table()
                
                filename_only = os.path.basename(file_path)
                messagebox.showinfo("Успешно", f"Загружено {len(self.tokens_data)} токенов из файла:\n{filename_only}")
                if hasattr(self, 'status_label'):
                    self.status_label.config(text=f"Loaded tokens from {filename_only}")
                logger.info(f"Loaded tokens from: {file_path}")
        except Exception as e:
            logger.error(f"Error selecting JSON file: {e}")
            messagebox.showerror("Ошибка", f"Не удалось выбрать файл: {str(e)}")

    def setup_theme(self):
        """Настроить тёмную тему для ttk-виджетов"""
        try:
            style = ttk.Style(self.root)
            # Надёжная база для кастомизации
            try:
                style.theme_use('clam')
            except Exception:
                pass
            bg = '#000000'
            fg = '#ffffff'
            accent = '#0f0f0f'
            hover = '#1a1a1a'
            
            # Загружаем сохраненные цвета если есть
            try:
                if os.path.exists('ui_colors.json'):
                    with open('ui_colors.json', 'r') as f:
                        saved_colors = json.load(f)
                        bg = saved_colors.get('bg', bg)
                        fg = saved_colors.get('fg', fg)
                        accent = saved_colors.get('accent', accent)
                        hover = saved_colors.get('hover', hover)
                        logger.info(f"Loaded saved UI colors: bg={bg}, fg={fg}, accent={accent}, hover={hover}")
            except Exception as e:
                logger.error(f"Error loading saved UI colors: {e}")
            self.root.tk_setPalette(background=bg, foreground=fg, activeBackground=hover, activeForeground=fg)
            # Общие контейнеры
            style.configure('TFrame', background=bg)
            style.configure('TLabelframe', background=bg, foreground=fg)
            style.configure('TLabelframe.Label', background=bg, foreground=fg)
            # Тексты и подписи
            style.configure('TLabel', background=bg, foreground=fg)
            # Кнопки
            style.configure('TButton', background=accent, foreground=fg)
            style.map('TButton', background=[('active', hover)])
            # Комбобокс
            style.configure('TCombobox', fieldbackground=bg, background=accent, foreground=fg)
            style.map('TCombobox', fieldbackground=[('readonly', bg)], foreground=[('readonly', fg)], background=[('readonly', accent)])
            # Поля ввода (если будут)
            style.configure('TEntry', fieldbackground=bg, foreground=fg, background=accent)
            # Заголовки таблицы Treeview
            style.configure('Treeview.Heading', background=bg, foreground=fg, relief='flat')
            style.map('Treeview.Heading', background=[('active', hover)])
            # Сама таблица Treeview (строки с данными)
            style.configure('Treeview', background=bg, foreground=fg, fieldbackground=bg, borderwidth=0)
            style.map('Treeview', background=[('selected', accent)], foreground=[('selected', fg)])
            # Чекбоксы
            style.configure('TCheckbutton', background=bg, foreground=fg)
            style.map('TCheckbutton', background=[('active', bg)])
            # Scrollbar (черный)
            style.configure('Vertical.TScrollbar', background=bg, troughcolor=bg, bordercolor=bg, arrowcolor=fg)
            style.map('Vertical.TScrollbar', background=[('active', hover)])
        except Exception as e:
            logger.error(f"Failed to apply dark theme: {e}")
    
    def process_monitor_queue(self):
        """Обработка очереди сообщений от фонового мониторинга - EVENT DRIVEN MODE"""
        start_time = time.perf_counter()
        messages_processed = 0
        need_table_refresh = False
        pending_before = len(self.pending_updates)
        queue_size = None
        try:
            queue_size = self.background_monitor.gui_queue.qsize()
        except Exception:
            queue_size = None
        refreshed = False
        
        try:
            # Обрабатываем ВСЕ сообщения из очереди за один проход (до 50 сообщений)
            while messages_processed < 20:
                try:
                    message = self.background_monitor.gui_queue.get_nowait()
                    messages_processed += 1
                    
                    if message['type'] == 'high_spread':
                        self.handle_high_spread_alert(message)
                    elif message['type'] == 'batch_update':
                        # Обновляем всю таблицу сразу при пакетном обновлении
                        if hasattr(self, 'spread_tree'):
                            self.refresh_spread_table()
                            refreshed = True
                            logger.info("Таблица обновлена пакетно")
                    elif message['type'] == 'price_update':
                        # Фиксируем токены, которые нужно пересчитать
                        token_name = message.get('token_name')
                        if token_name:
                            self.pending_updates.add(token_name)
                        need_table_refresh = True
                        
                except queue.Empty:
                    break
            
            if need_table_refresh and hasattr(self, 'spread_tree'):
                update_list = list(self.pending_updates)
                self.update_spread_table(token_names=update_list if update_list else None)
                refreshed = True
                self.last_table_update = time.time()
                
                if hasattr(self, 'status_label'):
                    update_count = len(update_list)
                    self.status_label.config(
                        text=f"⚡ Live updates: {update_count} tokens | {messages_processed} msgs"
                    )

                self.pending_updates.clear()
                self.update_scheduled = False
                
        except Exception as e:
            logger.error(f"Error in process_monitor_queue: {e}")
        finally:
            duration = time.perf_counter() - start_time
            log_perf_event(
                "process_monitor_queue",
                duration,
                threshold=0.2,
                messages=messages_processed,
                queue_size=queue_size,
                pending_before=pending_before,
                pending_after=len(self.pending_updates),
                refreshed=int(refreshed)
            )
        
        # EVENT-DRIVEN: проверяем очередь с регулируемым интервалом, чтобы не блокировать UI
        self.root.after(self.queue_poll_interval, self.process_monitor_queue)
    
    def execute_pending_update(self):
        """Выполняет отложенное обновление таблицы (для debouncing)"""
        start_time = time.perf_counter()
        updates_to_apply = len(self.pending_updates)
        if len(self.pending_updates) > 0 and hasattr(self, 'spread_tree'):
            update_list = list(self.pending_updates)
            self.update_spread_table(token_names=update_list)
            self.last_table_update = time.time()
            
            # Обновляем статус
            if hasattr(self, 'status_label'):
                update_count = len(update_list)
                self.status_label.config(
                    text=f"⚡ Live updates (manual trigger): {update_count} tokens"
                )
            
            self.pending_updates.clear()
        
        self.update_scheduled = False
        duration = time.perf_counter() - start_time
        log_perf_event(
            "execute_pending_update",
            duration,
            threshold=0.2,
            updates=updates_to_apply
        )
    
    def handle_high_spread_alert(self, message):
        """Обработка уведомления о высоком спреде"""
        token_name = message['token']
        spread = message['spread']
        price1 = message.get('price1', message.get('cex_price'))
        price2 = message.get('price2', message.get('dex_price'))
        exchange1 = message.get('exchange1', 'CEX')
        exchange2 = message.get('exchange2', 'DEX')
        message_timestamp = message.get('timestamp', time.time())
        
        # Проверяем, не отключены ли алерты
        if self.background_monitor.disable_alerts:
            return
        
        # Дополнительная проверка: не показываем дублирующиеся алерты
        # Создаем ключ для этого конкретного алерта
        alert_key = f"{token_name}_{exchange1}_{exchange2}_{message_timestamp}"
        
        # Проверяем, не был ли уже показан этот алерт
        if not hasattr(self, '_shown_alerts'):
            self._shown_alerts = set()
        
        # Проверяем, не был ли уже показан алерт для этого токена недавно (cooldown)
        current_time = time.time()
        if hasattr(self, '_last_alert_time'):
            time_since_last = current_time - self._last_alert_time.get(token_name, 0)
            if time_since_last < 1.0:  # Минимум 1 секунда между алертами для одного токена в GUI
                logger.debug(f"Skipping duplicate alert in GUI for {token_name} - cooldown active ({time_since_last:.2f}s)")
                return
        else:
            self._last_alert_time = {}
        
        # Запоминаем время последнего алерта для этого токена
        self._last_alert_time[token_name] = current_time
        
        # Логика гистерезиса уже обработана в background_monitor
        # Здесь просто показываем алерт, который был отправлен из монитора
        # Состояние уже установлено в мониторе, так что не нужно проверять повторно
        
        logger.info(f"High spread alert ({exchange1} vs {exchange2}): {token_name} - {spread:.2f}%")
        
        # Показываем уведомление с указанием бирж
        alert_msg = f"🚨 High spread detected!\n\nToken: {token_name}\nSpread: {spread:.2f}%\n{exchange1} Price: {price1:.6f}\n{exchange2} Price: {price2:.6f}\n\nOpen chart?"
        
        # Звуковой сигнал
        try:
            import winsound
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        except ImportError:
            try:
                import os
                os.system('echo \a')
            except:
                pass
        
        # Создаем временное окно для настройки messagebox
        temp_window = tk.Toplevel(self.root)
        temp_window.withdraw()  # Скрываем окно
        temp_window.attributes('-topmost', True)  # Устанавливаем поверх всех окон
        
        # Показываем messagebox
        result = messagebox.askyesno("🚨 High Spread Alert", alert_msg, parent=temp_window)
        
        # Закрываем временное окно
        temp_window.destroy()
        
        if result:
            # Копируем тикер в буфер обмена
            ticker = f"{token_name}USDT"
            try:
                pyperclip.copy(ticker)
                logger.info(f"Copied ticker to clipboard: {ticker}")
            except Exception as e:
                logger.error(f"Failed to copy to clipboard: {e}")
            
            # Находим полные данные токена из списка
            token_data = None
            for token in self.tokens_data:
                if token['name'] == token_name:
                    token_data = token
                    break
            
            if token_data:
                # Автоматически открываем график
                self.open_chart_for_token(token_data)
            else:
                logger.error(f"Token {token_name} not found in tokens list")
                messagebox.showerror("Error", f"Token {token_name} not found in tokens list")
    
    def open_chart_for_token(self, token):
        """Открытие графика для конкретного токена"""
        if self.use_external_chart:
            self._open_external_chart_process(token)
            return

        if CLICK_LOGGER_ENABLED:
            click_logger.info("=== OPENING CHART FOR TOKEN ===")
            click_logger.info("Token data: %s", token)
        try:
            address = token['address']
            symbol = token['name']
            chain_hint = token.get('chain')
            
            if CLICK_LOGGER_ENABLED:
                click_logger.info("Opening chart for %s (address: %s, chain: %s)", symbol, address, chain_hint)
            
            # Создаем новое окно для графика
            chart_window = tk.Toplevel(self.root)
            chart_window.title(f"{symbol} Price Chart (Auto-opened)")
            chart_window.geometry("500x350")
            chart_window.configure(bg='#2b2b2b')
            
            # Позиционируем окно в правом верхнем углу экрана с каскадным расположением
            screen_width = chart_window.winfo_screenwidth()
            screen_height = chart_window.winfo_screenheight()
            window_width = 500
            window_height = 350
            
            # Вычисляем позицию для каскадного расположения
            x_position = screen_width - window_width - 20  # 20px отступ от края
            y_position = 20 + (self.open_chart_count * 370)  # Каждое окно на 370px ниже предыдущего
            
            chart_window.geometry(f"{window_width}x{window_height}+{x_position}+{y_position}")
            
            # Увеличиваем счетчик открытых окон
            self.open_chart_count += 1
            
            # Тёмная шапка окна (Windows)
            enable_dark_title_bar(chart_window)
            
            # Применяем настройку "поверх всех окон" если она включена
            if self.charts_always_on_top:
                chart_window.attributes('-topmost', True)
            
            # Создаем график с настройками видимости бирж
            chart = HybridChart(chart_window, exchange_visibility=self.get_exchange_visibility(), parent_gui=self)
            chart.current_symbol = symbol
            
            # Встраиваем matplotlib в tkinter
            canvas = FigureCanvasTkAgg(chart.fig, chart_window)
            canvas.draw()
            canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
            
            # Панель управления
            control_frame = ttk.Frame(chart_window)
            control_frame.pack(fill=tk.X, padx=10, pady=5)
            
            stop_button = ttk.Button(control_frame, text="Stop Chart", 
                                   command=lambda: self.stop_chart(chart, chart_window))
            stop_button.pack(side=tk.LEFT)
            
            # Кнопки управления масштабом
            zoom_frame = ttk.Frame(control_frame)
            zoom_frame.pack(side=tk.LEFT, padx=(20, 0))
            
            ttk.Button(zoom_frame, text="🔍+", 
                      command=lambda: self.zoom_in(chart)).pack(side=tk.LEFT, padx=2)
            ttk.Button(zoom_frame, text="🔍-", 
                      command=lambda: self.zoom_out(chart)).pack(side=tk.LEFT, padx=2)
            ttk.Button(zoom_frame, text="🏠 Reset", 
                      command=lambda: self.reset_zoom(chart)).pack(side=tk.LEFT, padx=2)
            
            # Подсказка
            help_label = ttk.Label(control_frame, text="💡 Mouse wheel: zoom | Left drag: pan", 
                                 font=('Arial', 8), foreground='gray')
            help_label.pack(side=tk.LEFT, padx=(20, 0))
            
            # Ползунки для отступов таблички спредов
            # Вертикальный отступ
            v_spacing_label = ttk.Label(control_frame, text="V-Spacing:", 
                                       font=('Arial', 8))
            v_spacing_label.pack(side=tk.LEFT, padx=(20, 5))
            
            chart.spread_table_base_v_spacing = 0.04
            v_spacing_var = tk.DoubleVar(value=0.04)
            v_spacing_slider = tk.Scale(
                chart_window,
                from_=0.02,
                to=0.08,
                resolution=0.005,
                orient=tk.HORIZONTAL,
                variable=v_spacing_var,
                command=lambda val: self.update_spread_table_spacing(chart, val, 'vertical'),
                bg='#2b2b2b',
                fg='white',
                troughcolor='#333333',
                highlightthickness=0
            )
            v_spacing_slider.pack(fill=tk.X, padx=10)
            
            # Горизонтальный отступ
            h_spacing_label = ttk.Label(control_frame, text="H-Spacing:", 
                                       font=('Arial', 8))
            h_spacing_label.pack(side=tk.LEFT, padx=(20, 5))
            
            chart.spread_table_h_offset_multiplier = 8.5
            h_spacing_var = tk.DoubleVar(value=8.5)
            h_spacing_slider = tk.Scale(
                chart_window,
                from_=4.0,
                to=12.0,
                resolution=0.5,
                orient=tk.HORIZONTAL,
                variable=h_spacing_var,
                command=lambda val: self.update_spread_table_spacing(chart, val, 'horizontal'),
                bg='#2b2b2b',
                fg='white',
                troughcolor='#333333',
                highlightthickness=0
            )
            h_spacing_slider.pack(fill=tk.X, padx=10)
            
            # Добавляем график в список активных
            self.charts.append((chart, chart_window))
            
            # Устанавливаем обработчик закрытия окна
            chart_window.protocol("WM_DELETE_WINDOW", lambda: self.stop_chart(chart, chart_window))
            
            # Запускаем логику обновления цен
            chart.current_chain_hint = chain_hint
            chart.start(address, symbol, self.background_monitor)
            
            # Применяем настройки "Always on top" при необходимости
            chart.update_visibility(self.get_exchange_visibility())
            self.status_label.config(text=f"Chart opened for {symbol}")
        except Exception as e:
            logger.error(f"Error opening chart: {e}", exc_info=True)
            messagebox.showerror("Error", f"Failed to open chart: {str(e)}")
    
    def close_chart_window(self, chart, chart_window):
        """Закрытие окна графика с уменьшением счетчика"""
        # Уменьшаем счетчик открытых окон
        if self.open_chart_count > 0:
            self.open_chart_count -= 1
        
        # Останавливаем график и закрываем окно
        self.stop_chart(chart, chart_window)
    
    def toggle_charts_always_on_top(self):
        """Переключение режима 'поверх всех окон' для всех графиков"""
        self.charts_always_on_top = not self.charts_always_on_top
        
        # Применяем настройку ко всем открытым графикам (matplotlib/Tkinter)
        for chart, chart_window in self.charts:
            try:
                chart_window.attributes('-topmost', self.charts_always_on_top)
            except Exception as e:
                logger.error(f"Error setting topmost attribute: {e}")
        
        # Применяем настройку к PyQtGraph графикам через Win32 API
        self._apply_always_on_top_to_pyqt_charts(self.charts_always_on_top)
        
        # Обновляем текст кнопки
        if hasattr(self, 'always_on_top_button'):
            if self.charts_always_on_top:
                self.always_on_top_button.config(text="📌 Charts: Always On Top ✓")
            else:
                self.always_on_top_button.config(text="📌 Charts: Always On Top")
        
        logger.info(f"Charts always on top: {self.charts_always_on_top}")
    
    def toggle_spread_charts_always_on_top(self):
        """Переключение режима 'поверх всех окон' для всех Spread History Charts"""
        self.spread_charts_always_on_top = not self.spread_charts_always_on_top
        
        # Применяем настройку ко всем открытым Spread Charts (matplotlib/Tkinter)
        for spread_chart in self.spread_charts:
            try:
                if hasattr(spread_chart, 'window'):
                    spread_chart.window.attributes('-topmost', self.spread_charts_always_on_top)
                    # Обновляем внутренний флаг spread chart
                    spread_chart.always_on_top = self.spread_charts_always_on_top
            except Exception as e:
                logger.error(f"Error setting topmost attribute for spread chart: {e}")
        
        # Применяем настройку к PyQtGraph спредовым графикам через Win32 API
        self._apply_always_on_top_to_pyqt_spread_charts(self.spread_charts_always_on_top)
        
        # Обновляем текст кнопки
        if hasattr(self, 'spread_always_on_top_button'):
            if self.spread_charts_always_on_top:
                self.spread_always_on_top_button.config(text="📊 Spread Charts: Always On Top ✓")
            else:
                self.spread_always_on_top_button.config(text="📊 Spread Charts: Always On Top")
        
        logger.info(f"Spread charts always on top: {self.spread_charts_always_on_top}")
    
    def _apply_always_on_top_to_pyqt_charts(self, always_on_top: bool):
        """Применение флага 'поверх всех окон' к PyQtGraph графикам через Win32 API"""
        try:
            import win32gui
            import win32con
        except ImportError:
            # Если win32gui не доступен, пытаемся использовать альтернативный метод
            logger.warning("win32gui not available, cannot set always-on-top for PyQtGraph charts")
            return
        
        # Ищем все окна с заголовком "PyQtGraph Hybrid Chart"
        def enum_windows_callback(hwnd, windows):
            if win32gui.IsWindowVisible(hwnd):
                window_title = win32gui.GetWindowText(hwnd)
                if "PyQtGraph Hybrid Chart" in window_title:
                    windows.append((hwnd, window_title))
        
        windows = []
        try:
            win32gui.EnumWindows(enum_windows_callback, windows)
        except Exception as e:
            logger.error(f"Error enumerating windows: {e}")
            return
        
        # Применяем флаг к найденным окнам
        for hwnd, title in windows:
            try:
                # Используем SetWindowPos напрямую для установки флага "поверх всех окон"
                # Это более надежный способ, чем изменение стилей окна
                win32gui.SetWindowPos(
                    hwnd,
                    win32con.HWND_TOPMOST if always_on_top else win32con.HWND_NOTOPMOST,
                    0, 0, 0, 0,
                    win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW
                )
                
                logger.info(f"Set always-on-top={always_on_top} for window: {title}")
            except Exception as e:
                logger.error(f"Error setting always-on-top for window {title}: {e}")
    
    def _apply_always_on_top_to_pyqt_spread_charts(self, always_on_top: bool):
        """Применение флага 'поверх всех окон' к PyQtGraph спредовым графикам через Win32 API"""
        try:
            import win32gui
            import win32con
        except ImportError:
            # Если win32gui не доступен, пытаемся использовать альтернативный метод
            logger.warning("win32gui not available, cannot set always-on-top for PyQtGraph spread charts")
            return
        
        # Ищем все окна с заголовком "Spread History"
        def enum_windows_callback(hwnd, windows):
            if win32gui.IsWindowVisible(hwnd):
                window_title = win32gui.GetWindowText(hwnd)
                if "Spread History" in window_title:
                    windows.append((hwnd, window_title))
        
        windows = []
        try:
            win32gui.EnumWindows(enum_windows_callback, windows)
        except Exception as e:
            logger.error(f"Error enumerating windows: {e}")
            return
        
        # Применяем флаг к найденным окнам
        for hwnd, title in windows:
            try:
                # Используем SetWindowPos напрямую для установки флага "поверх всех окон"
                # Это более надежный способ, чем изменение стилей окна
                win32gui.SetWindowPos(
                    hwnd,
                    win32con.HWND_TOPMOST if always_on_top else win32con.HWND_NOTOPMOST,
                    0, 0, 0, 0,
                    win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW
                )
                
                logger.info(f"Set always-on-top={always_on_top} for spread chart window: {title}")
            except Exception as e:
                logger.error(f"Error setting always-on-top for spread chart window {title}: {e}")
    
    def start_background_monitoring(self):
        """Запуск фонового мониторинга"""
        if self.background_monitor.running:
            messagebox.showinfo("Info", "Background monitoring is already running")
            return
        
        self.background_monitor.start_monitoring()
        self.start_monitor_button.config(text="Start Background Monitor ✓")
        self.status_label.config(text="⚡ Event-driven mode | Updates on WebSocket data (50ms debounce)")
        logger.info("Background monitoring started from GUI - EVENT DRIVEN MODE")
        
        # Запускаем периодическое обновление статистики в консоль
        # УБРАНО: автоматическое обновление статистики по таймеру
        # Статистика теперь обновляется event-driven при изменении данных
        # self.schedule_stats_update()
    
    def stop_background_monitoring(self):
        """Остановка фонового мониторинга"""
        if not self.background_monitor.running:
            messagebox.showinfo("Info", "Background monitoring is not running")
            return
        
        self.background_monitor.stop_monitoring()
        self.start_monitor_button.config(text="Start Background Monitor")
        self.status_label.config(text="Background monitoring stopped")
        logger.info("Background monitoring stopped from GUI")
    
    def show_connection_stats(self):
        """Показывает статистику оптимизированных подключений"""
        try:
            stats = self.background_monitor.get_connection_stats()
            
            old_approach = stats['monitored_tokens'] * stats['total_exchanges']
            new_approach = stats.get('total_connections', stats['active_connections'])
            savings = ((old_approach - new_approach) / old_approach * 100) if old_approach > 0 else 0
            
            # Подсчитываем токены с ценами и без цен
            price_stats = self.get_price_statistics()
            
            message = f"""📊 Статистика оптимизированных подключений:

🔗 Активных подключений: {stats['active_connections']}
🏢 Всего бирж: {stats['total_exchanges']}
🔌 Всего WebSocket подключений: {stats.get('total_connections', stats['active_connections'])}
📈 Подписанных символов: {stats['total_symbols']}
🪙 Мониторимых токенов: {stats['monitored_tokens']}

⚡ ОПТИМИЗАЦИЯ:
• Старый подход: {old_approach} подключений (по 1 на токен)
• Новый подход: {new_approach} подключений (батчи)
• Экономия: {savings:.1f}%

🎨 СТАТУС ТОКЕНОВ:
• 🟢 Цветные (с ценами): {price_stats['tokens_with_prices']} из {price_stats['total_tokens']}
• ⚪ Серые (без цен): {price_stats['tokens_without_prices']} из {price_stats['total_tokens']}
• 📊 Процент покрытия: {price_stats['coverage_percent']:.1f}%

📋 ПО БИРЖАМ:
• MEXC: {price_stats['mexc_count']} токенов
• Binance: {price_stats['binance_count']} токенов
• Bybit: {price_stats['bybit_count']} токенов
• OKX: {price_stats['okx_count']} токенов
• Bitget: {price_stats['bitget_count']} токенов
• DEX: {price_stats['dex_count']} токенов

✅ Результат: Стабильная работа с минимальным количеством подключений!"""
            
            messagebox.showinfo("Статистика подключений", message)
        except Exception as e:
            messagebox.showerror("Ошибка", f"Не удалось получить статистику: {e}")
    
    def get_price_statistics(self):
        """Подсчитывает статистику по ценам токенов"""
        total_tokens = len(self.tokens_data)
        tokens_with_prices = 0
        tokens_without_prices = 0
        
        # Счетчики по биржам
        exchange_counts = {
            'mexc': 0,
            'binance': 0,
            'bybit': 0,
            'okx': 0,
            'bitget': 0,
            'dex': 0
        }
        
        for token in self.tokens_data:
            token_name = token['name']
            
            # Пропускаем токены из черного списка
            if self.background_monitor.is_blacklisted(token_name):
                total_tokens -= 1
                continue
            
            price_data = self.background_monitor.price_data.get(token_name, {})
            
            # Проверяем есть ли хоть одна цена
            has_price = False
            for exchange in ['mexc', 'binance', 'bybit', 'okx', 'bitget', 'dex']:
                if price_data.get(exchange) is not None:
                    has_price = True
                    exchange_counts[exchange] += 1
            
            if has_price:
                tokens_with_prices += 1
            else:
                tokens_without_prices += 1
        
        coverage_percent = (tokens_with_prices / total_tokens * 100) if total_tokens > 0 else 0
        
        return {
            'total_tokens': total_tokens,
            'tokens_with_prices': tokens_with_prices,
            'tokens_without_prices': tokens_without_prices,
            'coverage_percent': coverage_percent,
            'mexc_count': exchange_counts['mexc'],
            'binance_count': exchange_counts['binance'],
            'bybit_count': exchange_counts['bybit'],
            'okx_count': exchange_counts['okx'],
            'bitget_count': exchange_counts['bitget'],
            'dex_count': exchange_counts['dex']
        }
    
    def schedule_stats_update(self):
        """Периодически выводит статистику в консоль"""
        if self.background_monitor.running:
            stats = self.get_price_statistics()
            
            print("\n" + "="*80)
            print("📊 СТАТИСТИКА ТОКЕНОВ:")
            print("="*80)
            print(f"🟢 Цветные (с ценами):  {stats['tokens_with_prices']:3d} / {stats['total_tokens']} ({stats['coverage_percent']:.1f}%)")
            print(f"⚪ Серые (без цен):     {stats['tokens_without_prices']:3d} / {stats['total_tokens']}")
            print()
            print("📋 ПО БИРЖАМ:")
            print(f"  • MEXC:    {stats['mexc_count']:3d} токенов")
            print(f"  • Binance: {stats['binance_count']:3d} токенов")
            print(f"  • Bybit:   {stats['bybit_count']:3d} токенов  {'⚠️ НЕ РАБОТАЕТ!' if stats['bybit_count'] == 0 else '✅'}")
            print(f"  • OKX:     {stats['okx_count']:3d} токенов")
            print(f"  • Bitget:  {stats['bitget_count']:3d} токенов  {'⚠️ НЕ РАБОТАЕТ!' if stats['bitget_count'] == 0 else '✅'}")
            print(f"  • DEX:     {stats['dex_count']:3d} токенов")
            print("="*80 + "\n")
            
            # Обновление каждые 5 секунд
            self.root.after(5000, self.schedule_stats_update)
    
    def open_monitor_settings(self):
        """Открытие настроек мониторинга"""
        MonitorSettingsDialog(self.root, self.background_monitor)
    
    def open_color_settings(self):
        """Открытие окна настройки цветов интерфейса"""
        # Создаем диалоговое окно
        color_dialog = tk.Toplevel(self.root)
        color_dialog.title("🎨 Настройка цветов интерфейса")
        color_dialog.geometry("600x700")
        color_dialog.configure(bg='#2b2b2b')
        color_dialog.transient(self.root)
        color_dialog.grab_set()
        
        # Центрируем окно
        color_dialog.geometry("+%d+%d" % (self.root.winfo_rootx() + 100, self.root.winfo_rooty() + 50))
        
        # Главный фрейм с прокруткой
        main_frame = ttk.Frame(color_dialog, padding="20")
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # Заголовок
        title_label = ttk.Label(main_frame, text="Настройка цветов интерфейса", 
                               font=("Arial", 14, "bold"))
        title_label.pack(pady=(0, 10))
        
        # Подсказка
        hint_label = ttk.Label(main_frame, 
                              text="Введите HEX-коды цветов (например: #2b2b2b или 2b2b2b)\nИзменения применяются мгновенно!", 
                              font=("Arial", 9), foreground='gray')
        hint_label.pack(pady=(0, 15))
        
        # Canvas для прокрутки
        canvas = tk.Canvas(main_frame, bg='#2b2b2b', highlightthickness=0)
        scrollbar = ttk.Scrollbar(main_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Текущие цвета из setup_theme
        current_colors = {
            'bg': '#000000',
            'fg': '#ffffff',
            'accent': '#0f0f0f',
            'hover': '#1a1a1a'
        }
        
        # Загружаем сохраненные цвета если есть
        try:
            if os.path.exists('ui_colors.json'):
                with open('ui_colors.json', 'r') as f:
                    saved_colors = json.load(f)
                    current_colors.update(saved_colors)
                    # Обновляем цвета спреда если они были изменены
                    if hasattr(self, 'spread_colors'):
                        for key in ['low_spread', 'medium_spread', 'high_spread', 'no_data']:
                            if key in saved_colors:
                                self.spread_colors[key] = saved_colors[key]
        except Exception as e:
            logger.error(f"Error loading saved colors: {e}")
        
        # Функция для создания поля ввода цвета
        def create_color_input(parent, label_text, color_key, default_value):
            row = ttk.Frame(parent)
            row.pack(fill=tk.X, pady=8, padx=10)
            
            # Метка
            label = ttk.Label(row, text=label_text, width=25, font=("Arial", 10))
            label.pack(side=tk.LEFT, padx=5)
            
            # Поле ввода
            entry = ttk.Entry(row, width=15, font=("Arial", 10))
            entry.pack(side=tk.LEFT, padx=5)
            entry.insert(0, default_value)
            
            # Превью цвета
            preview_canvas = tk.Canvas(row, width=40, height=25, bg=default_value, 
                                      highlightthickness=1, highlightbackground='white')
            preview_canvas.pack(side=tk.LEFT, padx=5)
            
            # Кнопка применения
            apply_btn = ttk.Button(row, text="Apply", width=8,
                                  command=lambda: apply_color(color_key, entry.get(), preview_canvas))
            apply_btn.pack(side=tk.LEFT, padx=5)
            
            return entry
        
        # Функция применения цвета
        def apply_color(color_key, hex_value, preview_canvas=None):
            try:
                # Нормализуем hex-код
                hex_value = hex_value.strip()
                if not hex_value.startswith('#'):
                    hex_value = '#' + hex_value
                
                # Проверяем валидность
                if len(hex_value) != 7:
                    raise ValueError("Invalid length")
                int(hex_value[1:], 16)  # Проверяем что это hex
                
                # Обновляем превью если есть
                if preview_canvas:
                    preview_canvas.config(bg=hex_value)
                
                # Применяем к UI
                style = ttk.Style(self.root)
                
                if color_key == 'bg':
                    # Основной фон
                    self.root.configure(bg=hex_value)
                    style.configure('TFrame', background=hex_value)
                    style.configure('TLabelframe', background=hex_value)
                    style.configure('TLabelframe.Label', background=hex_value)
                    style.configure('TLabel', background=hex_value)
                    style.configure('Treeview', background=hex_value, fieldbackground=hex_value)
                    style.configure('Treeview.Heading', background=hex_value)
                    style.configure('TCheckbutton', background=hex_value)
                    current_colors['bg'] = hex_value
                    
                elif color_key == 'fg':
                    # Цвет текста
                    style.configure('TLabel', foreground=hex_value)
                    style.configure('Treeview', foreground=hex_value)
                    style.configure('Treeview.Heading', foreground=hex_value)
                    style.configure('TCheckbutton', foreground=hex_value)
                    current_colors['fg'] = hex_value
                    
                elif color_key == 'accent':
                    # Акцентный цвет (кнопки, выделение)
                    style.configure('TButton', background=hex_value)
                    style.configure('TCombobox', background=hex_value)
                    style.map('Treeview', background=[('selected', hex_value)])
                    current_colors['accent'] = hex_value
                    
                elif color_key == 'hover':
                    # Цвет при наведении
                    style.map('TButton', background=[('active', hex_value)])
                    style.map('Treeview.Heading', background=[('active', hex_value)])
                    current_colors['hover'] = hex_value
                    
                elif color_key == 'table_bg':
                    # Специально для таблицы - фон
                    style.configure('Treeview', background=hex_value, fieldbackground=hex_value)
                    style.configure('Treeview.Heading', background=hex_value)
                    
                elif color_key == 'table_fg':
                    # Специально для таблицы - текст
                    style.configure('Treeview', foreground=hex_value)
                    style.configure('Treeview.Heading', foreground=hex_value)
                    
                elif color_key == 'table_selected':
                    # Цвет выделенной строки
                    style.map('Treeview', background=[('selected', hex_value)])
                
                elif color_key in ['low_spread', 'medium_spread', 'high_spread', 'no_data']:
                    # Цвета спреда в таблице
                    if hasattr(self, 'spread_colors'):
                        self.spread_colors[color_key] = hex_value
                        self.apply_spread_colors()
                        current_colors[color_key] = hex_value
                
                logger.info(f"Applied color {color_key}: {hex_value}")
                
            except Exception as e:
                messagebox.showerror("Ошибка", f"Неверный формат HEX-кода!\nПример: #2b2b2b или 2b2b2b\n\nОшибка: {e}")
        
        # Создаем секции с полями ввода
        
        # === ОСНОВНЫЕ ЦВЕТА ===
        section1 = ttk.LabelFrame(scrollable_frame, text="Основные цвета", padding="10")
        section1.pack(fill=tk.X, pady=5)
        
        create_color_input(section1, "🖼️ Фон окна:", 'bg', current_colors['bg'])
        create_color_input(section1, "📝 Цвет текста:", 'fg', current_colors['fg'])
        create_color_input(section1, "🎯 Акцент (кнопки):", 'accent', current_colors['accent'])
        create_color_input(section1, "👆 При наведении:", 'hover', current_colors['hover'])
        
        # === ЦВЕТА ТАБЛИЦЫ ===
        section2 = ttk.LabelFrame(scrollable_frame, text="Таблица токенов", padding="10")
        section2.pack(fill=tk.X, pady=5)
        
        create_color_input(section2, "📋 Фон таблицы:", 'table_bg', current_colors.get('table_bg', current_colors['bg']))
        create_color_input(section2, "✍️ Текст таблицы:", 'table_fg', current_colors.get('table_fg', current_colors['fg']))
        create_color_input(section2, "✅ Выделенная строка:", 'table_selected', current_colors.get('table_selected', current_colors['accent']))
        
        # === ЦВЕТА СПРЕДА ===
        section2_5 = ttk.LabelFrame(scrollable_frame, text="Цвета спреда в таблице", padding="10")
        section2_5.pack(fill=tk.X, pady=5)
        
        create_color_input(section2_5, "🟢 Низкий спред (<2%):", 'low_spread', current_colors.get('low_spread', '#2d5a2d'))
        create_color_input(section2_5, "🟡 Средний спред (2-5%):", 'medium_spread', current_colors.get('medium_spread', '#8b6914'))
        create_color_input(section2_5, "🔴 Высокий спред (>5%):", 'high_spread', current_colors.get('high_spread', '#8b3a3a'))
        create_color_input(section2_5, "⚪ Нет данных:", 'no_data', current_colors.get('no_data', '#4a4a4a'))
        
        # === БЫСТРЫЕ ПРЕСЕТЫ ===
        section3 = ttk.LabelFrame(scrollable_frame, text="Быстрые темы (пресеты)", padding="10")
        section3.pack(fill=tk.X, pady=5)
        
        presets = [
            ("Черная (по умолчанию)", {'bg': '#000000', 'fg': '#ffffff', 'accent': '#0f0f0f', 'hover': '#1a1a1a', 
             'low_spread': '#2d5a2d', 'medium_spread': '#8b6914', 'high_spread': '#8b3a3a'}),
            ("Темно-серая", {'bg': '#2b2b2b', 'fg': '#ffffff', 'accent': '#3b3b3b', 'hover': '#4b4b4b',
             'low_spread': '#2d5a2d', 'medium_spread': '#8b6914', 'high_spread': '#8b3a3a'}),
            ("Синяя", {'bg': '#0a0e27', 'fg': '#00d4ff', 'accent': '#1a2645', 'hover': '#2a3655',
             'low_spread': '#1a4d1a', 'medium_spread': '#8b6914', 'high_spread': '#8b3a3a'}),
            ("Зеленая матрица", {'bg': '#001a00', 'fg': '#00ff41', 'accent': '#003300', 'hover': '#004d00',
             'low_spread': '#00ff00', 'medium_spread': '#ffff00', 'high_spread': '#ff0000'}),
            ("Фиолетовая", {'bg': '#1a0033', 'fg': '#ff00ff', 'accent': '#330066', 'hover': '#4d0099',
             'low_spread': '#2d5a2d', 'medium_spread': '#8b6914', 'high_spread': '#8b3a3a'}),
            ("Светлая", {'bg': '#f0f0f0', 'fg': '#000000', 'accent': '#d0d0d0', 'hover': '#e0e0e0',
             'low_spread': '#90ee90', 'medium_spread': '#ffeb3b', 'high_spread': '#ff6b6b'}),
        ]
        
        def apply_preset(preset_colors):
            for key, value in preset_colors.items():
                apply_color(key, value)
            color_dialog.destroy()
            messagebox.showinfo("Успешно", "Тема применена!\nНастройки сохранены.")
            save_colors()
        
        preset_buttons = ttk.Frame(section3)
        preset_buttons.pack(fill=tk.X, pady=5)
        
        for i, (name, colors) in enumerate(presets):
            row = i // 2
            col = i % 2
            btn = ttk.Button(preset_buttons, text=name, width=25,
                           command=lambda c=colors: apply_preset(c))
            btn.grid(row=row, column=col, padx=5, pady=3)
        
        # === КНОПКИ УПРАВЛЕНИЯ ===
        buttons_frame = ttk.Frame(scrollable_frame)
        buttons_frame.pack(fill=tk.X, pady=15)
        
        def save_colors():
            try:
                with open('ui_colors.json', 'w') as f:
                    json.dump(current_colors, f, indent=2, ensure_ascii=False)
                logger.info("UI colors saved")
            except Exception as e:
                logger.error(f"Error saving colors: {e}")
        
        def reset_colors():
            if messagebox.askyesno("Сброс", "Сбросить все цвета к черной теме по умолчанию?"):
                default = {'bg': '#000000', 'fg': '#ffffff', 'accent': '#0f0f0f', 'hover': '#1a1a1a'}
                for key, value in default.items():
                    apply_color(key, value)
                save_colors()
                color_dialog.destroy()
                messagebox.showinfo("Успешно", "Цвета сброшены!")
        
        ttk.Button(buttons_frame, text="💾 Сохранить", width=15,
                  command=lambda: [save_colors(), messagebox.showinfo("Успешно", "Настройки сохранены!")]).pack(side=tk.LEFT, padx=5)
        ttk.Button(buttons_frame, text="🔄 Сбросить", width=15,
                  command=reset_colors).pack(side=tk.LEFT, padx=5)
        ttk.Button(buttons_frame, text="✖️ Закрыть", width=15,
                  command=color_dialog.destroy).pack(side=tk.LEFT, padx=5)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
    
    def toggle_alerts(self):
        """Переключение состояния алертов"""
        self.background_monitor.disable_alerts = not self.background_monitor.disable_alerts
        
        if self.background_monitor.disable_alerts:
            self.toggle_alerts_button.config(text="🔔 Enable Alerts")
            self.status_label.config(text="High spread alerts disabled")
            logger.info("High spread alerts disabled")
        else:
            self.toggle_alerts_button.config(text="🔕 Disable Alerts")
            self.status_label.config(text="High spread alerts enabled")
            logger.info("High spread alerts enabled")
    
    def open_blacklist_dialog(self):
        """Открытие диалога управления черным списком"""
        BlacklistDialog(self.root, self.background_monitor, self)
    
    def on_exchange_visibility_changed(self):
        """Обработчик изменения видимости бирж"""
        # Обновляем видимость бирж в BackgroundMonitor
        self.background_monitor.update_exchange_visibility(self.get_exchange_visibility())
        
        # Обновляем таблицу спредов
        self.update_spread_table()
        
        # Обновляем все открытые графики
        for chart_tuple in self.charts:
            if isinstance(chart_tuple, tuple):
                chart = chart_tuple[0]  # Извлекаем chart из кортежа (chart, window)
            else:
                chart = chart_tuple
            
            if hasattr(chart, 'update_visibility'):
                chart.update_visibility(self.get_exchange_visibility())
        
        # Обновляем все открытые Spread History Charts
        for spread_chart in self.spread_charts:
            if hasattr(spread_chart, 'update_visibility'):
                spread_chart.update_visibility(self.get_exchange_visibility())
    
    def get_exchange_visibility(self):
        """Получить словарь видимости бирж"""
        return {key: var.get() for key, var in self.exchange_visibility.items()}
    
    
    def _rebuild_token_lookup(self):
        """Перестроить быстрый словарь токенов и очистить устаревший кеш."""
        try:
            self._token_lookup = {
                token['name']: token
                for token in self.tokens_data
                if isinstance(token, dict) and token.get('name')
            }
        except Exception as exc:
            logger.error(f"Failed to rebuild token lookup: {exc}")
            self._token_lookup = {}

        if self._token_row_cache:
            self._token_row_cache = {
                name: row
                for name, row in self._token_row_cache.items()
                if name in self._token_lookup
            }

    def _compute_visibility_signature(self, visibility):
        return tuple(sorted(key for key, value in visibility.items() if value))

    def _update_exchange_pairs(self, visibility):
        visible = {key: bool(value) for key, value in visibility.items()}
        self._exchange_pairs = [
            (ex1, ex2)
            for ex1, ex2 in self._base_exchange_pairs
            if visible.get(ex1, False) and visible.get(ex2, False)
        ]

    def _get_current_filters(self):
        filters = {}
        try:
            filters['show_only'] = bool(self.show_only_with_spread.get())
        except Exception:
            filters['show_only'] = False
        try:
            filters['include_hidden_tokens'] = bool(self.include_hidden_exchange_tokens.get())
        except Exception:
            filters['include_hidden_tokens'] = True
        try:
            filters['min_spread'] = float(self.min_spread_filter.get())
        except Exception:
            filters['min_spread'] = 0.0
        try:
            filters['max_rows'] = int(self.max_rows_display.get())
        except Exception:
            filters['max_rows'] = 200
        try:
            search_text = self.search_filter.get()
        except Exception:
            search_text = ""
        filters['search_text'] = (search_text or "").strip().upper()
        return filters

    def _filters_to_tuple(self, filters):
        return (
            filters.get('show_only', False),
            filters.get('include_hidden_tokens', True),
            float(filters.get('min_spread', 0.0)),
            int(filters.get('max_rows', 0)),
            filters.get('search_text', '')
        )

    def _build_visible_columns(self, visibility):
        columns = ['Token', 'Chain']
        if visibility.get('mexc'):
            columns.append('MEXC')
        if visibility.get('binance'):
            columns.append('Binance')
        if visibility.get('bybit'):
            columns.append('Bybit')
        if visibility.get('okx'):
            columns.append('OKX')
        if visibility.get('bitget'):
            columns.append('Bitget')
        if visibility.get('gate'):
            columns.append('Gate')
        if visibility.get('bingx'):
            columns.append('BingX')
        if visibility.get('dex'):
            columns.append('DEX Price')
        columns.append('Spread %')
        return columns

    def _compute_token_row(self, token, visibility, visibility_signature):
        token_name = token.get('name') if isinstance(token, dict) else None
        if not token_name:
            return None

        price_data = self.background_monitor.price_data.get(token_name, {})

        def safe_float(value):
            try:
                return float(value)
            except (TypeError, ValueError):
                return None

        has_real_address = False
        address = token.get('address') if isinstance(token, dict) else None
        if address:
            address_str = str(address).strip()
            has_real_address = bool(address_str) and address_str.upper() != 'FUTURES'

        prices = {}
        for exchange in ('mexc', 'binance', 'bybit', 'okx', 'bitget', 'gate', 'bingx', 'dex'):
            price = safe_float(price_data.get(exchange))
            if exchange == 'dex' and not has_real_address:
                price = None
            prices[exchange] = price

        available_exchanges = {exchange for exchange, price in prices.items() if price is not None}

        price_strings = {
            'mexc': f"{prices['mexc']:.8f}" if prices['mexc'] is not None else "",
            'binance': f"{prices['binance']:.8f}" if prices['binance'] is not None else "",
            'bybit': f"{prices['bybit']:.8f}" if prices['bybit'] is not None else "",
            'okx': f"{prices['okx']:.8f}" if prices['okx'] is not None else "",
            'bitget': f"{prices['bitget']:.8f}" if prices['bitget'] is not None else "",
            'gate': f"{prices['gate']:.8f}" if prices['gate'] is not None else "",
            'bingx': f"{prices['bingx']:.8f}" if prices['bingx'] is not None else "",
            'dex': f"{prices['dex']:.8f}" if prices['dex'] is not None else ""
        }

        spread_parts = []
        max_spread = 0.0
        best_pair = None

        for exchange1, exchange2 in self._exchange_pairs:
            price1 = prices.get(exchange1)
            price2 = prices.get(exchange2)
            if price1 is None or price2 is None:
                continue
            if price1 <= 0:
                continue

            spread = ((price2 - price1) / price1) * 100
            spread_abs = abs(spread)

            label1 = self._exchange_code_map.get(exchange1, exchange1.upper())
            label2 = self._exchange_code_map.get(exchange2, exchange2.upper())
            spread_parts.append(f"{label1}-{label2}:{spread:.2f}%")

            if spread_abs > max_spread:
                max_spread = spread_abs
                best_pair = (spread, price1, price2, exchange1, exchange2)

        has_any_price = any(value is not None for key, value in prices.items() if key != 'dex' or has_real_address)
        spread_str = " ".join(spread_parts) if spread_parts else "N/A"

        threshold = getattr(self.background_monitor, 'spread_threshold', 5.0)
        if max_spread >= threshold:
            tags = ('high_spread',)
        elif max_spread >= 2.0:
            tags = ('medium_spread',)
        elif has_any_price:
            tags = ('low_spread',)
        else:
            tags = ('no_data',)

        alerts = []
        if best_pair and max_spread >= threshold:
            spread_value, price1, price2, exchange1, exchange2 = best_pair
            alerts.append({
                'token': token,
                'spread': spread_value,
                'price1': price1,
                'price2': price2,
                'exchange1': self._exchange_display_names.get(exchange1, exchange1.upper()),
                'exchange2': self._exchange_display_names.get(exchange2, exchange2.upper())
            })

        values = (
            token_name,
            token.get('chain', '') if isinstance(token, dict) else '',
            price_strings['mexc'],
            price_strings['binance'],
            price_strings['bybit'],
            price_strings['okx'],
            price_strings['bitget'],
            price_strings['gate'],
            price_strings['bingx'],
            price_strings['dex'],
            spread_str
        )

        return {
            'token_name': token_name,
            'token': token,
            'chain': token.get('chain', '') if isinstance(token, dict) else '',
            'values': values,
            'tags': tags,
            'abs_spread': max_spread,
            'spread_str': spread_str,
            'has_any_price': has_any_price,
            'alerts': alerts,
            'blacklisted': self.background_monitor.is_blacklisted(token_name),
            'visibility_signature': visibility_signature,
            'available_exchanges': available_exchanges,
            'has_real_address': has_real_address
        }

    def _passes_filters(self, row, filters):
        if row.get('blacklisted'):
            return False

        search_text = filters.get('search_text', '')
        if search_text:
            token_match = search_text in row['token_name'].upper()
            chain_match = search_text in str(row.get('chain') or '').upper()
            if not (token_match or chain_match):
                return False

        if filters.get('show_only') and row.get('abs_spread', 0.0) < filters.get('min_spread', 0.0):
            return False

        include_hidden = filters.get('include_hidden_tokens', True)
        if not include_hidden:
            available = row.get('available_exchanges') or set()
            visible = filters.get('visible_exchanges') or set()
            hidden = filters.get('hidden_exchanges') or set()

            if 'dex' in visible and not row.get('has_real_address', False):
                return False

            if visible and not visible.issubset(available):
                return False

            if hidden and (hidden & available):
                return False

        return True

    def _prepare_display_rows(self, filters, visibility, visibility_signature):
        rows = []
        total_tokens = 0
        alerts = []

        for token in self.tokens_data:
            if not isinstance(token, dict):
                continue
            token_name = token.get('name')
            if not token_name:
                continue

            row = self._token_row_cache.get(token_name)
            if row is None or row.get('visibility_signature') != visibility_signature:
                row = self._compute_token_row(token, visibility, visibility_signature)
                if row is None:
                    continue
                self._token_row_cache[token_name] = row

            if row.get('blacklisted'):
                continue

            total_tokens += 1

            if self._passes_filters(row, filters):
                rows.append(row)

        rows.sort(key=lambda item: item.get('abs_spread', 0.0), reverse=True)

        max_rows = max(int(filters.get('max_rows', 0)), 0)
        if max_rows:
            rows = rows[:max_rows]

        formatted_rows = []
        for row in rows:
            formatted_rows.append({
                'token_name': row['token_name'],
                'token': row['token'],
                'chain': row['chain'],
                'values': row['values'],
                'tags': row['tags'],
                'abs_spread': row['abs_spread'],
                'alerts': row.get('alerts', [])
            })
            alerts.extend(row.get('alerts', []))

        return formatted_rows, total_tokens, alerts

    def update_spread_table(self, token_names=None):
        """Обновление таблицы спредов с переиспользованием кеша."""
        if not hasattr(self, 'spread_tree'):
            return

        visibility = self.get_exchange_visibility()
        visibility_signature = self._compute_visibility_signature(visibility)
        filters = self._get_current_filters()
        filters_signature = self._filters_to_tuple(filters)

        visible_set = {ex for ex, flag in visibility.items() if flag}
        hidden_set = {ex for ex, flag in visibility.items() if not flag}
        filters['visible_exchanges'] = visible_set
        filters['hidden_exchanges'] = hidden_set

        visible_columns = self._build_visible_columns(visibility)
        self.spread_tree['displaycolumns'] = visible_columns
        
        selected_items = self.spread_tree.selection()
        selected_token = None
        if selected_items:
            values = self.spread_tree.item(selected_items[0], 'values')
            if values:
                selected_token = values[0]

        if isinstance(token_names, str):
            token_names = [token_names]

        need_full_rebuild = (
            token_names is None
            or not self._token_row_cache
            or self._visibility_signature != visibility_signature
            or self._current_filters != filters_signature
        )

        tokens_to_recalc = set()
        if need_full_rebuild:
            self._token_row_cache.clear()
            tokens_to_recalc.update(self._token_lookup.keys())
        else:
            for name in token_names or []:
                if name in self._token_lookup:
                    tokens_to_recalc.add(name)

        self._visibility_signature = visibility_signature
        self._current_filters = filters_signature
        self._update_exchange_pairs(visibility)

        for token_name in tokens_to_recalc:
            token = self._token_lookup.get(token_name)
            if not token:
                continue
            row = self._compute_token_row(token, visibility, visibility_signature)
            if row is not None:
                self._token_row_cache[token_name] = row

        rows, total_tokens, alerts = self._prepare_display_rows(filters, visibility, visibility_signature)

        state = {
            'visibility': visibility,
            'visible_columns': visible_columns,
            'filters': filters,
            'selected_token': selected_token,
            'pending_updates_count': len(tokens_to_recalc),
            'scheduled_at': time.perf_counter()
        }

        self._latest_table_state = state
        self._table_pending_rows_count = len(rows)
        self._table_pending_total_tokens = total_tokens
        self._table_pending_selected_token = selected_token
        self._table_pending_state = state
        self._table_pending_alerts = alerts
        self._table_pending_ops = None
        self._table_pending_index = 0
        self._table_desired_order = []
        self._table_apply_start = time.perf_counter()
        self.table_update_in_progress = True
        self.table_update_pending = False

        result = {
            'rows': rows,
            'total_tokens': total_tokens,
            'alerts': alerts
        }

        self._apply_table_rows(state, result)

    def _schedule_table_compute(self):
        if self._latest_table_state is None:
            return
        if self.table_update_in_progress:
            self.table_update_pending = True
            return

        state = self._latest_table_state
        self.table_update_in_progress = True
        self.table_update_pending = False

        self.table_executor.submit(self._compute_table_rows_worker, state)

    def _compute_table_rows_worker(self, state):
        compute_start = time.perf_counter()
        try:
            result = self._build_table_rows(state)
        except Exception as exc:
            logger.exception("Error computing spread table rows")
            result = {
                'rows': [],
                'total_tokens': 0,
                'alerts': [],
                'error': str(exc)
            }
        compute_duration = time.perf_counter() - compute_start
        result['compute_duration'] = compute_duration
        log_perf_event(
            "table_compute",
            compute_duration,
            threshold=0.2,
            tokens=len(state.get('token_snapshots', [])),
            filtered=len(result.get('rows', [])),
            error=result.get('error')
        )
        self.root.after(0, lambda: self._apply_table_rows(state, result))

    def _build_table_rows(self, state):
        visibility = state['visibility']
        spread_threshold = state['spread_threshold']
        filters = state['filters']

        show_only = filters['show_only']
        min_spread_filter = filters['min_spread']
        max_rows = filters['max_rows']
        search_text = filters['search_text']

        token_data_list = []
        alerts = []

        def safe_float(value):
            try:
                return float(value)
            except (TypeError, ValueError):
                return None

        for snapshot in state['token_snapshots']:
            if snapshot['blacklisted']:
                continue
                
            token = snapshot['token']
            token_name = snapshot['token_name']
            chain = snapshot['chain']
            prices = snapshot['prices']

            mexc_price = safe_float(prices.get('mexc'))
            binance_price = safe_float(prices.get('binance'))
            bybit_price = safe_float(prices.get('bybit'))
            okx_price = safe_float(prices.get('okx'))
            bitget_price = safe_float(prices.get('bitget'))
            gate_price = safe_float(prices.get('gate'))
            bingx_price = safe_float(prices.get('bingx'))
            dex_price = safe_float(prices.get('dex'))

            mexc_str = f"{mexc_price:.8f}" if mexc_price is not None else ""
            binance_str = f"{binance_price:.8f}" if binance_price is not None else ""
            bybit_str = f"{bybit_price:.8f}" if bybit_price is not None else ""
            okx_str = f"{okx_price:.8f}" if okx_price is not None else ""
            bitget_str = f"{bitget_price:.8f}" if bitget_price is not None else ""
            gate_str = f"{gate_price:.8f}" if gate_price is not None else ""
            bingx_str = f"{bingx_price:.8f}" if bingx_price is not None else ""

            has_dex_address = token.get('address') and str(token.get('address')).upper() != 'FUTURES'
            dex_str = f"{dex_price:.8f}" if (has_dex_address and dex_price is not None) else ""
            
            mexc_dex_spread = None
            binance_dex_spread = None
            bybit_dex_spread = None
            okx_dex_spread = None
            bitget_dex_spread = None
            gate_dex_spread = None
            bingx_dex_spread = None
            mexc_binance_spread = None
            mexc_bybit_spread = None
            mexc_okx_spread = None
            mexc_bitget_spread = None
            mexc_gate_spread = None
            binance_bybit_spread = None
            binance_okx_spread = None
            binance_bitget_spread = None
            binance_gate_spread = None
            binance_bingx_spread = None
            bybit_okx_spread = None
            bybit_bitget_spread = None
            bybit_gate_spread = None
            bybit_bingx_spread = None
            okx_bitget_spread = None
            okx_bingx_spread = None
            okx_gate_spread = None
            bitget_gate_spread = None
            mexc_bingx_spread = None
            gate_bingx_spread = None
            max_spread = 0
            
            spread_parts = []

            if mexc_price and dex_price and mexc_price > 0 and visibility.get('mexc') and visibility.get('dex'):
                mexc_dex_spread = ((dex_price - mexc_price) / mexc_price) * 100
                max_spread = max(max_spread, abs(mexc_dex_spread))
            
            if binance_price and dex_price and binance_price > 0 and visibility.get('binance') and visibility.get('dex'):
                binance_dex_spread = ((dex_price - binance_price) / binance_price) * 100
                max_spread = max(max_spread, abs(binance_dex_spread))
            
            if bybit_price and dex_price and bybit_price > 0 and visibility.get('bybit') and visibility.get('dex'):
                bybit_dex_spread = ((dex_price - bybit_price) / bybit_price) * 100
                max_spread = max(max_spread, abs(bybit_dex_spread))
            
            if mexc_price and binance_price and mexc_price > 0 and visibility.get('mexc') and visibility.get('binance'):
                mexc_binance_spread = ((binance_price - mexc_price) / mexc_price) * 100
                max_spread = max(max_spread, abs(mexc_binance_spread))
            
            if mexc_price and bybit_price and mexc_price > 0 and visibility.get('mexc') and visibility.get('bybit'):
                mexc_bybit_spread = ((bybit_price - mexc_price) / mexc_price) * 100
                max_spread = max(max_spread, abs(mexc_bybit_spread))
            
            if binance_price and bybit_price and binance_price > 0 and visibility.get('binance') and visibility.get('bybit'):
                binance_bybit_spread = ((bybit_price - binance_price) / binance_price) * 100
                max_spread = max(max_spread, abs(binance_bybit_spread))
            
            if okx_price and dex_price and okx_price > 0 and visibility.get('okx') and visibility.get('dex'):
                okx_dex_spread = ((dex_price - okx_price) / okx_price) * 100
                max_spread = max(max_spread, abs(okx_dex_spread))
            
            if bitget_price and dex_price and bitget_price > 0 and visibility.get('bitget') and visibility.get('dex'):
                bitget_dex_spread = ((dex_price - bitget_price) / bitget_price) * 100
                max_spread = max(max_spread, abs(bitget_dex_spread))
            
            if gate_price and dex_price and gate_price > 0 and visibility.get('gate') and visibility.get('dex'):
                gate_dex_spread = ((dex_price - gate_price) / gate_price) * 100
                max_spread = max(max_spread, abs(gate_dex_spread))
            
            if bingx_price and dex_price and bingx_price > 0 and visibility.get('bingx') and visibility.get('dex'):
                bingx_dex_spread = ((dex_price - bingx_price) / bingx_price) * 100
                max_spread = max(max_spread, abs(bingx_dex_spread))
            
            if mexc_price and okx_price and mexc_price > 0 and visibility.get('mexc') and visibility.get('okx'):
                mexc_okx_spread = ((okx_price - mexc_price) / mexc_price) * 100
                max_spread = max(max_spread, abs(mexc_okx_spread))
            
            if binance_price and okx_price and binance_price > 0 and visibility.get('binance') and visibility.get('okx'):
                binance_okx_spread = ((okx_price - binance_price) / binance_price) * 100
                max_spread = max(max_spread, abs(binance_okx_spread))
            
            if bybit_price and okx_price and bybit_price > 0 and visibility.get('bybit') and visibility.get('okx'):
                bybit_okx_spread = ((okx_price - bybit_price) / bybit_price) * 100
                max_spread = max(max_spread, abs(bybit_okx_spread))
            
            if mexc_price and bitget_price and mexc_price > 0 and visibility.get('mexc') and visibility.get('bitget'):
                mexc_bitget_spread = ((bitget_price - mexc_price) / mexc_price) * 100
                max_spread = max(max_spread, abs(mexc_bitget_spread))
            
            if mexc_price and gate_price and mexc_price > 0 and visibility.get('mexc') and visibility.get('gate'):
                mexc_gate_spread = ((gate_price - mexc_price) / mexc_price) * 100
                max_spread = max(max_spread, abs(mexc_gate_spread))
            
            if mexc_price and bingx_price and mexc_price > 0 and visibility.get('mexc') and visibility.get('bingx'):
                mexc_bingx_spread = ((bingx_price - mexc_price) / mexc_price) * 100
                max_spread = max(max_spread, abs(mexc_bingx_spread))
            
            if binance_price and bitget_price and binance_price > 0 and visibility.get('binance') and visibility.get('bitget'):
                binance_bitget_spread = ((bitget_price - binance_price) / binance_price) * 100
                max_spread = max(max_spread, abs(binance_bitget_spread))
            
            if binance_price and gate_price and binance_price > 0 and visibility.get('binance') and visibility.get('gate'):
                binance_gate_spread = ((gate_price - binance_price) / binance_price) * 100
                max_spread = max(max_spread, abs(binance_gate_spread))
            
            if binance_price and bingx_price and binance_price > 0 and visibility.get('binance') and visibility.get('bingx'):
                binance_bingx_spread = ((bingx_price - binance_price) / binance_price) * 100
                max_spread = max(max_spread, abs(binance_bingx_spread))
            
            if bybit_price and bitget_price and bybit_price > 0 and visibility.get('bybit') and visibility.get('bitget'):
                bybit_bitget_spread = ((bitget_price - bybit_price) / bybit_price) * 100
                max_spread = max(max_spread, abs(bybit_bitget_spread))
            
            if bybit_price and gate_price and bybit_price > 0 and visibility.get('bybit') and visibility.get('gate'):
                bybit_gate_spread = ((gate_price - bybit_price) / bybit_price) * 100
                max_spread = max(max_spread, abs(bybit_gate_spread))
            
            if bybit_price and bingx_price and bybit_price > 0 and visibility.get('bybit') and visibility.get('bingx'):
                bybit_bingx_spread = ((bingx_price - bybit_price) / bybit_price) * 100
                max_spread = max(max_spread, abs(bybit_bingx_spread))
            
            if okx_price and bitget_price and okx_price > 0 and visibility.get('okx') and visibility.get('bitget'):
                okx_bitget_spread = ((bitget_price - okx_price) / okx_price) * 100
                max_spread = max(max_spread, abs(okx_bitget_spread))
            
            if okx_price and gate_price and okx_price > 0 and visibility.get('okx') and visibility.get('gate'):
                okx_gate_spread = ((gate_price - okx_price) / okx_price) * 100
                max_spread = max(max_spread, abs(okx_gate_spread))
            
            if okx_price and bingx_price and okx_price > 0 and visibility.get('okx') and visibility.get('bingx'):
                okx_bingx_spread = ((bingx_price - okx_price) / okx_price) * 100
                max_spread = max(max_spread, abs(okx_bingx_spread))
            
            if bitget_price and gate_price and bitget_price > 0 and visibility.get('bitget') and visibility.get('gate'):
                bitget_gate_spread = ((gate_price - bitget_price) / bitget_price) * 100
                max_spread = max(max_spread, abs(bitget_gate_spread))
            
            if gate_price and bingx_price and gate_price > 0 and visibility.get('gate') and visibility.get('bingx'):
                gate_bingx_spread = ((bingx_price - gate_price) / gate_price) * 100
                max_spread = max(max_spread, abs(gate_bingx_spread))
            
            spread_parts = []
            if mexc_dex_spread is not None:
                spread_parts.append(f"M-D:{mexc_dex_spread:.2f}%")
            if binance_dex_spread is not None:
                spread_parts.append(f"B-D:{binance_dex_spread:.2f}%")
            if bybit_dex_spread is not None:
                spread_parts.append(f"By-D:{bybit_dex_spread:.2f}%")
            if mexc_binance_spread is not None:
                spread_parts.append(f"M-B:{mexc_binance_spread:.2f}%")
            if mexc_bybit_spread is not None:
                spread_parts.append(f"M-By:{mexc_bybit_spread:.2f}%")
            if binance_bybit_spread is not None:
                spread_parts.append(f"B-By:{binance_bybit_spread:.2f}%")
            if okx_dex_spread is not None:
                spread_parts.append(f"O-D:{okx_dex_spread:.2f}%")
            if bitget_dex_spread is not None:
                spread_parts.append(f"Bg-D:{bitget_dex_spread:.2f}%")
            if gate_dex_spread is not None:
                spread_parts.append(f"G-D:{gate_dex_spread:.2f}%")
            if bingx_dex_spread is not None:
                spread_parts.append(f"Bx-D:{bingx_dex_spread:.2f}%")
            if mexc_okx_spread is not None:
                spread_parts.append(f"M-O:{mexc_okx_spread:.2f}%")
            if binance_okx_spread is not None:
                spread_parts.append(f"B-O:{binance_okx_spread:.2f}%")
            if mexc_bitget_spread is not None:
                spread_parts.append(f"M-Bg:{mexc_bitget_spread:.2f}%")
            if mexc_gate_spread is not None:
                spread_parts.append(f"M-G:{mexc_gate_spread:.2f}%")
            if mexc_bingx_spread is not None:
                spread_parts.append(f"M-Bx:{mexc_bingx_spread:.2f}%")
            if binance_bitget_spread is not None:
                spread_parts.append(f"B-Bg:{binance_bitget_spread:.2f}%")
            if binance_gate_spread is not None:
                spread_parts.append(f"B-G:{binance_gate_spread:.2f}%")
            if binance_bingx_spread is not None:
                spread_parts.append(f"B-Bx:{binance_bingx_spread:.2f}%")
            if bybit_bitget_spread is not None:
                spread_parts.append(f"By-Bg:{bybit_bitget_spread:.2f}%")
            if bybit_gate_spread is not None:
                spread_parts.append(f"By-G:{bybit_gate_spread:.2f}%")
            if bybit_bingx_spread is not None:
                spread_parts.append(f"By-Bx:{bybit_bingx_spread:.2f}%")
            if okx_bitget_spread is not None:
                spread_parts.append(f"O-Bg:{okx_bitget_spread:.2f}%")
            if okx_bingx_spread is not None:
                spread_parts.append(f"O-Bx:{okx_bingx_spread:.2f}%")
            if okx_gate_spread is not None:
                spread_parts.append(f"O-G:{okx_gate_spread:.2f}%")
            if bitget_gate_spread is not None:
                spread_parts.append(f"Bg-G:{bitget_gate_spread:.2f}%")
            if gate_bingx_spread is not None:
                spread_parts.append(f"G-Bx:{gate_bingx_spread:.2f}%")
            if bybit_okx_spread is not None:
                spread_parts.append(f"By-O:{bybit_okx_spread:.2f}%")
            
            if spread_parts:
                spread_str = " ".join(spread_parts)
            else:
                spread_str = ""
                max_spread = 0
            
            tags = ('low_spread',)
            if max_spread >= spread_threshold:
                alert_info = None
                if mexc_dex_spread is not None and abs(mexc_dex_spread) == max_spread and mexc_price and dex_price:
                    alert_info = (mexc_dex_spread, mexc_price, dex_price, "MEXC", "DEX")
                elif binance_dex_spread is not None and abs(binance_dex_spread) == max_spread and binance_price and dex_price:
                    alert_info = (binance_dex_spread, binance_price, dex_price, "Binance", "DEX")
                elif bybit_dex_spread is not None and abs(bybit_dex_spread) == max_spread and bybit_price and dex_price:
                    alert_info = (bybit_dex_spread, bybit_price, dex_price, "Bybit", "DEX")
                elif mexc_binance_spread is not None and abs(mexc_binance_spread) == max_spread and mexc_price and binance_price:
                    alert_info = (mexc_binance_spread, mexc_price, binance_price, "MEXC", "Binance")
                elif mexc_bybit_spread is not None and abs(mexc_bybit_spread) == max_spread and mexc_price and bybit_price:
                    alert_info = (mexc_bybit_spread, mexc_price, bybit_price, "MEXC", "Bybit")
                elif binance_bybit_spread is not None and abs(binance_bybit_spread) == max_spread and binance_price and bybit_price:
                    alert_info = (binance_bybit_spread, binance_price, bybit_price, "Binance", "Bybit")
                elif okx_dex_spread is not None and abs(okx_dex_spread) == max_spread and okx_price and dex_price:
                    alert_info = (okx_dex_spread, okx_price, dex_price, "OKX", "DEX")
                elif mexc_okx_spread is not None and abs(mexc_okx_spread) == max_spread and mexc_price and okx_price:
                    alert_info = (mexc_okx_spread, mexc_price, okx_price, "MEXC", "OKX")
                elif binance_okx_spread is not None and abs(binance_okx_spread) == max_spread and binance_price and okx_price:
                    alert_info = (binance_okx_spread, binance_price, okx_price, "Binance", "OKX")
                elif bybit_okx_spread is not None and abs(bybit_okx_spread) == max_spread and bybit_price and okx_price:
                    alert_info = (bybit_okx_spread, bybit_price, okx_price, "Bybit", "OKX")
                elif bitget_dex_spread is not None and abs(bitget_dex_spread) == max_spread and bitget_price and dex_price:
                    alert_info = (bitget_dex_spread, bitget_price, dex_price, "Bitget", "DEX")
                elif gate_dex_spread is not None and abs(gate_dex_spread) == max_spread and gate_price and dex_price:
                    alert_info = (gate_dex_spread, gate_price, dex_price, "Gate", "DEX")
                elif mexc_bitget_spread is not None and abs(mexc_bitget_spread) == max_spread and mexc_price and bitget_price:
                    alert_info = (mexc_bitget_spread, mexc_price, bitget_price, "MEXC", "Bitget")
                elif mexc_gate_spread is not None and abs(mexc_gate_spread) == max_spread and mexc_price and gate_price:
                    alert_info = (mexc_gate_spread, mexc_price, gate_price, "MEXC", "Gate")
                elif binance_bitget_spread is not None and abs(binance_bitget_spread) == max_spread and binance_price and bitget_price:
                    alert_info = (binance_bitget_spread, binance_price, bitget_price, "Binance", "Bitget")
                elif binance_gate_spread is not None and abs(binance_gate_spread) == max_spread and binance_price and gate_price:
                    alert_info = (binance_gate_spread, binance_price, gate_price, "Binance", "Gate")
                elif bybit_bitget_spread is not None and abs(bybit_bitget_spread) == max_spread and bybit_price and bitget_price:
                    alert_info = (bybit_bitget_spread, bybit_price, bitget_price, "Bybit", "Bitget")
                elif bybit_gate_spread is not None and abs(bybit_gate_spread) == max_spread and bybit_price and gate_price:
                    alert_info = (bybit_gate_spread, bybit_price, gate_price, "Bybit", "Gate")
                elif okx_bitget_spread is not None and abs(okx_bitget_spread) == max_spread and okx_price and bitget_price:
                    alert_info = (okx_bitget_spread, okx_price, bitget_price, "OKX", "Bitget")
                elif okx_gate_spread is not None and abs(okx_gate_spread) == max_spread and okx_price and gate_price:
                    alert_info = (okx_gate_spread, okx_price, gate_price, "OKX", "Gate")
                elif gate_bingx_spread is not None and abs(gate_bingx_spread) == max_spread and gate_price and bingx_price:
                    alert_info = (gate_bingx_spread, gate_price, bingx_price, "Gate", "BingX")

                tags = ('high_spread',)
                if alert_info:
                    # Проверяем состояние алерта перед добавлением в список
                    # Преобразуем отображаемые имена бирж в внутренние имена для ключа состояния
                    exchange_name_map = {
                        'MEXC': 'mexc',
                        'Binance': 'binance',
                        'Bybit': 'bybit',
                        'OKX': 'okx',
                        'Bitget': 'bitget',
                        'Gate': 'gate',
                        'BingX': 'bingx',
                        'DEX': 'dex',
                        'CEX': 'cex'
                    }
                    exchange1_internal = exchange_name_map.get(alert_info[3], alert_info[3].lower())
                    exchange2_internal = exchange_name_map.get(alert_info[4], alert_info[4].lower())
                    state_key = f"{token_name}_{exchange1_internal}_{exchange2_internal}"
                    
                    # Проверяем состояние алерта через монитор
                    abs_spread_value = abs(alert_info[0])
                    current_alert_state = self.background_monitor.alert_state.get(state_key, False)
                    
                    # ЛОГИКА ГИСТЕРЕЗИСА:
                    # 1. Если спред < порога сброса → сбрасываем состояние (если было True)
                    # 2. Если спред >= порога алерта И состояние False → добавляем алерт
                    # 3. Если спред >= порога алерта И состояние True → не добавляем (избегаем спама)
                    # 4. Если спред между порогом сброса и порогом алерта → ничего не делаем
                    
                    if abs_spread_value < self.background_monitor.alert_reset_threshold:
                        # Спред упал ниже порога сброса - сбрасываем состояние
                        if current_alert_state:
                            self.background_monitor.alert_state[state_key] = False
                            logger.debug(f"Alert state reset in table for {token_name} ({alert_info[3]} vs {alert_info[4]}) - spread dropped to {abs_spread_value:.2f}%")
                        # Не добавляем алерт, так как спред ниже порога сброса
                    elif abs_spread_value >= spread_threshold:
                        # Спред >= порога алерта
                        if not current_alert_state:
                            # Состояние False - добавляем алерт
                            alerts.append({
                                'token': token,
                                'spread': alert_info[0],
                                'price1': alert_info[1],
                                'price2': alert_info[2],
                                'exchange1': alert_info[3],
                                'exchange2': alert_info[4]
                            })
                        else:
                            # Состояние уже True - не добавляем алерт (избегаем спама)
                            logger.debug(f"Skipping alert for {token_name} ({alert_info[3]} vs {alert_info[4]}) - alert already sent, spread: {abs_spread_value:.2f}%")
                    # else: спред между порогом сброса и порогом алерта - ничего не делаем
            elif max_spread >= 2.0:
                tags = ('medium_spread',)
            else:
                has_any_price = any([mexc_price, binance_price, bybit_price, okx_price, bitget_price, gate_price, bingx_price, dex_price])
                if has_any_price:
                    tags = ('low_spread',)
                else:
                    tags = ('no_data',)
            
            token_data_list.append({
                'token_name': token_name,
                'chain': chain,
                'values': (
                    token_name,
                    chain,
                    mexc_str,
                    binance_str,
                    bybit_str,
                    okx_str,
                    bitget_str,
                    gate_str,
                    bingx_str,
                    dex_str,
                    "N/A" if max_spread == 0 else ""  # placeholder, будет заменён ниже
                ),
                'spread_str': None,
                'abs_spread': max_spread,
                'tags': tags,
                'spread_parts': spread_parts
            })

        for entry in token_data_list:
            spread_parts = entry.pop('spread_parts')
            spread_str = " ".join(spread_parts) if spread_parts else "N/A"
            values = list(entry['values'])
            values[-1] = spread_str
            entry['values'] = tuple(values)
            entry['spread_str'] = spread_str

        token_data_list.sort(key=lambda x: x['abs_spread'], reverse=True)
        
        total_tokens = len(token_data_list)
        
        if search_text:
            token_data_list = [t for t in token_data_list if search_text in t['token_name'].upper()]
        
        if show_only:
            token_data_list = [t for t in token_data_list if t['abs_spread'] >= min_spread_filter]

        displayed_list = token_data_list[:max_rows]

        return {
            'rows': displayed_list,
            'total_tokens': total_tokens,
            'alerts': alerts
        }

    def _apply_table_rows(self, state, result):
        if not hasattr(self, 'spread_tree'):
            self.table_update_in_progress = False
            return

        if result.get('error'):
            logger.error("Spread table compute error: %s", result['error'])

        rows = result.get('rows', [])
        total_tokens = result.get('total_tokens', 0)

        apply_start = time.perf_counter()

        desired_token_set = {row['token_name'] for row in rows}
        if self.current_row_order:
            self.current_row_order = [token for token in self.current_row_order if token in desired_token_set]
        for token_name in list(self.spread_tree_items.keys()):
            if token_name not in desired_token_set:
                item_id = self.spread_tree_items.pop(token_name)
                if self.spread_tree.exists(item_id):
                    self.spread_tree.delete(item_id)
                self.rendered_rows.pop(token_name, None)

        previous_order = list(self.current_row_order)
        desired_order = []
        row_ops = []

        for index, row in enumerate(rows):
            token_name = row['token_name']
            values = row['values']
            tags = row['tags']
            item_id = self.spread_tree_items.get(token_name)
            cached = self.rendered_rows.get(token_name)

            needs_update = True
            if item_id and self.spread_tree.exists(item_id) and cached:
                if cached['values'] == values and cached['tags'] == tags:
                    needs_update = False

            should_move = (
                len(previous_order) <= index or
                previous_order[index] != token_name
            )

            row_ops.append({
                'index': index,
                'token_name': token_name,
                'values': values,
                'tags': tags,
                'item_id': item_id,
                'needs_update': needs_update or not item_id,
                'should_move': should_move or not item_id
            })
            desired_order.append(token_name)

        self._table_apply_start = apply_start
        self._table_pending_ops = row_ops
        self._table_pending_index = 0
        self._table_pending_alerts = result.get('alerts', [])
        self._table_pending_total_tokens = total_tokens
        self._table_pending_selected_token = state.get('selected_token')
        self._table_pending_state = state
        self._table_pending_rows_count = len(rows)
        self._table_desired_order = desired_order

        if not self._table_pending_ops:
            self._apply_table_rows_chunk(batch_size=0)
        else:
            self.root.after_idle(self._apply_table_rows_chunk)

    def _apply_table_rows_chunk(self, batch_size=30):
        if self._table_pending_ops is None:
            return

        total_ops = len(self._table_pending_ops)
        if total_ops == 0 or self._table_pending_index >= total_ops:
            self._finalize_table_apply()
            return

        start_time = time.perf_counter()
        end_index = min(self._table_pending_index + (batch_size or total_ops), total_ops)
        ops = self._table_pending_ops[self._table_pending_index:end_index]

        for op in ops:
            token_name = op['token_name']
            values = op['values']
            tags = op['tags']
            item_id = self.spread_tree_items.get(token_name)

            if item_id and self.spread_tree.exists(item_id):
                if op['needs_update']:
                    self.spread_tree.item(item_id, values=values, tags=tags)
                    self.rendered_rows[token_name] = {'values': values, 'tags': tags}
            else:
                item_id = self.spread_tree.insert('', 'end', values=values, tags=tags)
                self.spread_tree_items[token_name] = item_id
                self.rendered_rows[token_name] = {'values': values, 'tags': tags}

            if op['should_move'] and item_id:
                self.spread_tree.move(item_id, '', op['index'])

        self._table_pending_index = end_index

        if ops:
            chunk_duration = time.perf_counter() - start_time
            log_perf_event(
                "table_apply_chunk",
                chunk_duration,
                threshold=0.15,
                rows=len(ops)
            )

        if self._table_pending_index < total_ops:
            self.root.after(1, self._apply_table_rows_chunk)
        else:
            self._finalize_table_apply()

    def _finalize_table_apply(self):
        rows_count = self._table_pending_rows_count or 0
        total_tokens = self._table_pending_total_tokens or 0
        selected_token = self._table_pending_selected_token
        state = self._table_pending_state or {}

        if selected_token and selected_token in self.spread_tree_items:
            self.spread_tree.selection_set(self.spread_tree_items[selected_token])
        elif selected_token:
            self.spread_tree.selection_remove(self.spread_tree.selection())

        if hasattr(self, 'tokens_count_label'):
            self.tokens_count_label.config(text=f"Showing: {rows_count} / {total_tokens}")

        if not self.spread_colors_loaded:
            self.load_spread_colors()
            self.spread_colors_loaded = True
        self.apply_spread_colors()

        # ОТКЛЮЧЕНО: Алерты отправляются только из монитора через handle_high_spread_alert
        # Таблица не должна отправлять алерты, чтобы избежать дублирования
        # Монитор уже отправляет алерты в реальном времени через очередь
        # Если нужно включить алерты из таблицы, раскомментируйте код ниже:
        # for alert in self._table_pending_alerts:
        #     try:
        #         self.send_spread_alert(alert['token'], alert['spread'], alert['price1'], alert['price2'], alert['exchange1'], alert['exchange2'])
        #     except Exception as exc:
        #         logger.error(f"Error sending spread alert: {exc}")
        
        # Очищаем список алертов
        self._table_pending_alerts = []

        now = time.perf_counter()
        apply_duration = now - self._table_apply_start
        scheduled_at = state.get('scheduled_at')
        total_latency = now - scheduled_at if scheduled_at else None

        log_perf_event(
            "table_apply",
            apply_duration,
            threshold=0.15,
            rows=rows_count,
            total=total_tokens,
            pending=state.get('pending_updates_count')
        )
        if total_latency is not None:
            log_perf_event(
                "table_total_latency",
                total_latency,
                threshold=0.3,
                rows=rows_count,
                total=total_tokens,
                pending=state.get('pending_updates_count')
            )

        self.current_row_order = list(self._table_desired_order)

        # Очистка временных данных
        self._table_pending_ops = None
        self._table_pending_index = 0
        self._table_pending_alerts = []
        self._table_pending_total_tokens = 0
        self._table_pending_selected_token = None
        self._table_pending_state = None
        self._table_pending_rows_count = 0
        self._table_desired_order = []

        self.table_update_in_progress = False

        if self.table_update_pending:
            self.table_update_pending = False
            self._schedule_table_compute()
    
    def load_spread_colors(self):
        """Загрузка цветов спреда из файла настроек"""
        # Цвета по умолчанию
        self.spread_colors = {
            'high_spread': '#8b3a3a',      # Красный для высокого спреда (>5%)
            'medium_spread': '#8b6914',    # Желтый для среднего спреда (2-5%)
            'low_spread': '#2d5a2d',       # Зеленый для низкого спреда (<2%)
            'no_data': '#4a4a4a'           # Серый для отсутствия данных
        }
        
        # Загружаем из файла если есть
        try:
            if os.path.exists('ui_colors.json'):
                with open('ui_colors.json', 'r') as f:
                    saved_colors = json.load(f)
                    if 'high_spread' in saved_colors:
                        self.spread_colors['high_spread'] = saved_colors['high_spread']
                    if 'medium_spread' in saved_colors:
                        self.spread_colors['medium_spread'] = saved_colors['medium_spread']
                    if 'low_spread' in saved_colors:
                        self.spread_colors['low_spread'] = saved_colors['low_spread']
                    if 'no_data' in saved_colors:
                        self.spread_colors['no_data'] = saved_colors['no_data']
                    logger.info(f"Loaded spread colors from file")
        except Exception as e:
            logger.error(f"Error loading spread colors: {e}")
    
    def apply_spread_colors(self):
        """Применение цветов к тегам таблицы спреда"""
        self.spread_tree.tag_configure('high_spread', background=self.spread_colors['high_spread'], foreground='white')
        self.spread_tree.tag_configure('medium_spread', background=self.spread_colors['medium_spread'], foreground='white')
        self.spread_tree.tag_configure('low_spread', background=self.spread_colors['low_spread'], foreground='white')
        self.spread_tree.tag_configure('no_data', background=self.spread_colors['no_data'], foreground='white')
    
    def show_all_tokens(self):
        """Показать все токены без фильтрации"""
        self.show_only_with_spread.set(False)
        self.min_spread_filter.set(0.0)
        self.max_rows_display.set(1000)
        self.search_filter.set("")
        self.include_hidden_exchange_tokens.set(True)
        self.update_spread_table()
    
    def send_spread_alert(self, token, spread, price1, price2, exchange1="CEX", exchange2="DEX"):
        """Отправка алерта о высоком спреде из таблицы с логикой гистерезиса"""
        # Проверяем, не отключены ли алерты
        if self.background_monitor.disable_alerts:
            return
        
        # Проверяем валидность цен перед отправкой алерта
        if not price1 or not price2 or price1 <= 0 or price2 <= 0:
            logger.warning(f"Skipping alert for {token['name']} - invalid prices: {exchange1}={price1}, {exchange2}={price2}")
            return
        
        # Проверяем соотношение цен - если слишком большая разница, вероятно ошибка
        price_ratio = max(price1, price2) / min(price1, price2)
        if price_ratio > 100:
            logger.warning(f"Skipping alert for {token['name']} - suspicious price ratio: {exchange1}={price1}, {exchange2}={price2}")
            return
        
        # Преобразуем отображаемые имена бирж в внутренние имена для ключа состояния
        # Маппинг отображаемых имен в внутренние (как в мониторе)
        exchange_name_map = {
            'MEXC': 'mexc',
            'Binance': 'binance',
            'Bybit': 'bybit',
            'OKX': 'okx',
            'Bitget': 'bitget',
            'Gate': 'gate',
            'BingX': 'bingx',
            'DEX': 'dex',
            'CEX': 'cex'
        }
        exchange1_internal = exchange_name_map.get(exchange1, exchange1.lower())
        exchange2_internal = exchange_name_map.get(exchange2, exchange2.lower())
        
        # Создаем ключ состояния (как в мониторе)
        state_key = f"{token['name']}_{exchange1_internal}_{exchange2_internal}"
        
        # Проверяем состояние через монитор (логика гистерезиса)
        # Состояние уже проверено перед добавлением в список алертов,
        # но оставляем проверку для безопасности
        abs_spread = abs(spread)
        current_alert_state = self.background_monitor.alert_state.get(state_key, False)
        
        # Если алерт уже отправлен (состояние True), не отправляем повторно
        if current_alert_state:
            logger.debug(f"Alert already sent for {token['name']} ({exchange1} vs {exchange2}) - spread: {abs_spread:.2f}%, skipping")
            return
        
        # Устанавливаем состояние перед отправкой алерта (чтобы избежать повторной отправки)
        self.background_monitor.alert_state[state_key] = True
        logger.info(f"Sending alert for {token['name']} ({exchange1} vs {exchange2}) - spread: {abs_spread:.2f}% (state set to True)")
        
        # Звуковой сигнал
        try:
            import winsound
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        except ImportError:
            try:
                import os
                os.system('echo \a')
            except:
                pass
        
        # Показываем уведомление с указанием бирж
        alert_msg = f"🚨 HIGH SPREAD ALERT! 🚨\n\nToken: {token['name']}\nSpread: {spread:.2f}%\n{exchange1} Price: {price1:.6f}\n{exchange2} Price: {price2:.6f}\n\nOpen chart?"
        
        # Создаем временное окно для настройки messagebox
        temp_window = tk.Toplevel(self.root)
        temp_window.withdraw()  # Скрываем окно
        temp_window.attributes('-topmost', True)  # Устанавливаем поверх всех окон
        
        # Показываем messagebox
        result = messagebox.askyesno("🚨 High Spread Alert", alert_msg, parent=temp_window)
        
        # Закрываем временное окно
        temp_window.destroy()
        
        if result:
            # Копируем тикер в буфер обмена
            ticker = f"{token['name']}USDT"
            try:
                pyperclip.copy(ticker)
                logger.info(f"Copied ticker to clipboard: {ticker}")
            except Exception as e:
                logger.error(f"Failed to copy to clipboard: {e}")
            
            # Автоматически открываем график
            self.open_chart_for_token(token)
    
    def refresh_spread_table(self):
        """Обновление таблицы спредов (вызывается периодически)"""
        if hasattr(self, 'spread_tree'):
            self.update_spread_table()
    
    def on_spread_table_single_click(self, event):
        """Обработка одинарного клика по таблице спредов"""
        if CLICK_LOGGER_ENABLED:
            click_logger.info("=== SINGLE CLICK EVENT ===")
        # Получаем элемент под курсором
        item = self.spread_tree.identify_row(event.y)
        if CLICK_LOGGER_ENABLED:
            click_logger.info("Clicked item: %s", item)
        if item:
            # Выделяем элемент
            self.spread_tree.selection_set(item)
            
            # Получаем данные токена
            values = self.spread_tree.item(item, 'values')
            if CLICK_LOGGER_ENABLED:
                click_logger.info("Item values: %s", values)
            if values:
                token_name = values[0]
                if CLICK_LOGGER_ENABLED:
                    click_logger.info("Single click on token: %s", token_name)
                
                # Получаем теги элемента
                tags = self.spread_tree.item(item, 'tags')
                if CLICK_LOGGER_ENABLED:
                    click_logger.info("Item tags: %s", tags)
                
                # Копируем тикер в буфер обмена (например, RAILUSDT)
                ticker = f"{token_name}USDT"
                try:
                    pyperclip.copy(ticker)
                    if CLICK_LOGGER_ENABLED:
                        click_logger.info("Copied ticker to clipboard: %s", ticker)
                except Exception as e:
                    logger.error(f"Failed to copy to clipboard: {e}")
                    if CLICK_LOGGER_ENABLED:
                        click_logger.error("Failed to copy to clipboard: %s", e)
                
                # УБРАНО: задержка открытия графика
                # Теперь открываем сразу, используя умную логику обработки кликов
                self._handle_chart_open(token_name)
    
    def _handle_chart_open(self, token_name):
        """Умная обработка открытия графика (event-driven)"""
        if CLICK_LOGGER_ENABLED:
            click_logger.info("Opening chart for %s", token_name)
        
        # Проверяем, не было ли двойного клика
        if hasattr(self, '_double_click_handled') and self._double_click_handled:
            if CLICK_LOGGER_ENABLED:
                click_logger.info("Double click was handled, skipping single click for %s", token_name)
            self._double_click_handled = False
            return
        
        token_data = next((t for t in self.tokens_data if t['name'] == token_name), None)
        if token_data:
            self.open_chart_for_token(token_data)
        else:
            logger.error(f"Token {token_name} not found in tokens_data!")
            if CLICK_LOGGER_ENABLED:
                click_logger.error("Token %s not found in tokens_data!", token_name)
    
    def _delayed_open_chart(self, token_name):
        """Отложенное открытие графика (для избежания конфликта с двойным кликом)"""
        if CLICK_LOGGER_ENABLED:
            click_logger.info("=== DELAYED CHART OPEN for %s ===", token_name)
        # Проверяем, не было ли двойного клика
        if hasattr(self, '_double_click_handled') and self._double_click_handled:
            if CLICK_LOGGER_ENABLED:
                click_logger.info("Double click was handled, skipping single click for %s", token_name)
            self._double_click_handled = False
            return
        
        if CLICK_LOGGER_ENABLED:
            click_logger.info("Looking for token %s in tokens_data...", token_name)
            click_logger.info("Available tokens: %s", [t['name'] for t in self.tokens_data])
        
        # Находим токен в данных
        token_found = False
        for token in self.tokens_data:
            if token['name'] == token_name:
                if CLICK_LOGGER_ENABLED:
                    click_logger.info("Found token data for %s: %s", token_name, token)
                    click_logger.info("Opening chart for %s...", token_name)
                self.open_chart_for_token(token)
                token_found = True
                break
        
        if not token_found:
            logger.error(f"Token {token_name} not found in tokens_data!")
            if CLICK_LOGGER_ENABLED:
                click_logger.error("Token %s not found in tokens_data!", token_name)
                click_logger.error("Available tokens: %s", [t['name'] for t in self.tokens_data])
    
    def on_spread_table_double_click(self, event):
        """Обработка двойного клика по таблице спредов"""
        if CLICK_LOGGER_ENABLED:
            click_logger.info("=== DOUBLE CLICK EVENT ===")
        # Устанавливаем флаг, что двойной клик был обработан
        self._double_click_handled = True
        if CLICK_LOGGER_ENABLED:
            click_logger.info("Set _double_click_handled = True")
        
        item = self.spread_tree.selection()[0] if self.spread_tree.selection() else None
        if CLICK_LOGGER_ENABLED:
            click_logger.info("Double click item: %s", item)
        if item:
            values = self.spread_tree.item(item, 'values')
            if CLICK_LOGGER_ENABLED:
                click_logger.info("Double click values: %s", values)
            
            if values:
                token_name = values[0]
                if CLICK_LOGGER_ENABLED:
                    click_logger.info("Double click on token: %s", token_name)
                
                # Получаем теги элемента
                tags = self.spread_tree.item(item, 'tags')
                if CLICK_LOGGER_ENABLED:
                    click_logger.info("Double click tags: %s", tags)
                
                # Находим токен в данных
                token_found = False
                for token in self.tokens_data:
                    if token['name'] == token_name:
                        if CLICK_LOGGER_ENABLED:
                            click_logger.info("Found token data for %s: %s", token_name, token)
                            click_logger.info("Opening chart for %s...", token_name)
                        self.open_chart_for_token(token)
                        token_found = True
                        break
                
                if not token_found:
                    logger.error(f"Token {token_name} not found in tokens_data!")
                    if CLICK_LOGGER_ENABLED:
                        click_logger.error("Token %s not found in tokens_data!", token_name)
                        click_logger.error("Available tokens: %s", [t['name'] for t in self.tokens_data])
    

    def refresh_tokens(self):
        """Перечитать tokens.json и обновить выпадающий список без перезапуска"""
        try:
            previous_selection = ''
            if hasattr(self, 'token_combobox') and self.token_combobox is not None:
                previous_selection = self.token_combobox.get()
            if os.path.exists('tokens.json'):
                with open('tokens.json', 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self.tokens_data = data.get('tokens', [])
            else:
                self.tokens_data = []
            self._rebuild_token_lookup()
            self._token_row_cache.clear()
            self.update_token_combobox()
            # восстановить выбор, если он всё ещё существует
            token_names = [f"{t['name']} ({t['chain']})" for t in self.tokens_data]
            if (
                hasattr(self, 'token_combobox')
                and self.token_combobox is not None
                and previous_selection in token_names
            ):
                self.token_combobox.set(previous_selection)
            
            # Обновляем таблицу спредов
            if hasattr(self, 'spread_tree'):
                self.update_spread_table()
            
            self.status_label.config(text="Tokens reloaded")
            logger.info("Tokens reloaded from tokens.json")
        except Exception as e:
            logger.error(f"Error refreshing tokens: {e}")
            messagebox.showerror("Error", f"Failed to refresh tokens: {str(e)}")
    
    def add_token(self):
        """Добавление нового токена"""
        dialog = TokenDialog(self.root)
        if dialog.result:
            token = dialog.result
            self.tokens_data.append(token)
            self.save_tokens()
            self._rebuild_token_lookup()
            self._token_row_cache.clear()
            self.update_token_combobox()
            if hasattr(self, 'spread_tree'):
                self.update_spread_table()
            messagebox.showinfo("Success", f"Token {token['name']} added successfully!")
    
    def remove_token(self):
        """Удаление выбранного токена"""
        if not hasattr(self, 'token_combobox') or self.token_combobox is None:
            messagebox.showwarning("Warning", "Token selector is not available")
            return

        selected = self.token_combobox.get()
        if not selected:
            messagebox.showwarning("Warning", "Please select a token to remove")
            return
        
        if messagebox.askyesno("Confirm", f"Are you sure you want to remove {selected}?"):
            self.tokens_data = [t for t in self.tokens_data if f"{t['name']} ({t['chain']})" != selected]
            self.save_tokens()
            self._rebuild_token_lookup()
            self._token_row_cache.clear()
            self.update_token_combobox()
            if hasattr(self, 'spread_tree'):
                self.update_spread_table()
            messagebox.showinfo("Success", "Token removed successfully!")
    
    def update_token_combobox(self):
        """Обновление списка токенов в комбобоксе"""
        if not hasattr(self, 'token_combobox') or self.token_combobox is None:
            return

        # Поддержка обеих структур: с chain (спот) и без chain (фьючерсы)
        token_names = []
        for token in self.tokens_data:
            if 'chain' in token:
                token_names.append(f"{token['name']} ({token['chain']})")
            else:
                token_names.append(token['name'])
        self.token_combobox['values'] = token_names
        if token_names:
            self.token_combobox.set(token_names[0])
        
    def setup_ui(self):
        # Главный фрейм
        main_frame = ttk.Frame(self.root, padding="10")
        main_frame.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        
        # Настройка растягивания
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)
        for col in range(3):
            main_frame.columnconfigure(col, weight=1)
        main_frame.rowconfigure(3, weight=1)
        
        # Кнопки управления мониторингом
        monitor_buttons_frame = ttk.Frame(main_frame)
        monitor_buttons_frame.grid(row=0, column=0, columnspan=3, pady=10)
        
        self.start_monitor_button = ttk.Button(monitor_buttons_frame, text="Start Background Monitor ✓", 
                                             command=self.start_background_monitoring)
        self.start_monitor_button.pack(side=tk.LEFT, padx=5)
        
        self.stop_monitor_button = ttk.Button(monitor_buttons_frame, text="Stop Background Monitor", 
                                            command=self.stop_background_monitoring)
        self.stop_monitor_button.pack(side=tk.LEFT, padx=5)
        
        self.monitor_settings_button = ttk.Button(monitor_buttons_frame, text="Monitor Settings", 
                                                command=self.open_monitor_settings)
        self.monitor_settings_button.pack(side=tk.LEFT, padx=5)
        
        
        # Инициализируем кнопку с правильным текстом в зависимости от текущего состояния
        alert_button_text = "🔔 Enable Alerts" if self.background_monitor.disable_alerts else "🔕 Disable Alerts"
        self.toggle_alerts_button = ttk.Button(monitor_buttons_frame, text=alert_button_text, 
                                              command=self.toggle_alerts)
        self.toggle_alerts_button.pack(side=tk.LEFT, padx=5)
        
        self.blacklist_button = ttk.Button(monitor_buttons_frame, text="🚫 Blacklist", 
                                          command=self.open_blacklist_dialog)
        self.blacklist_button.pack(side=tk.LEFT, padx=5)
        
        # Кнопка "Always On Top" для окон графиков
        self.always_on_top_button = ttk.Button(monitor_buttons_frame, text="📌 Charts: Always On Top ✓", 
                                              command=self.toggle_charts_always_on_top)
        self.always_on_top_button.pack(side=tk.LEFT, padx=5)
        
        # Кнопка "Always On Top" для Spread History Charts
        self.spread_always_on_top_button = ttk.Button(monitor_buttons_frame, text="📊 Spread Charts: Always On Top ✓", 
                                                      command=self.toggle_spread_charts_always_on_top)
        self.spread_always_on_top_button.pack(side=tk.LEFT, padx=5)
        
        # Кнопка настройки цветов
        self.colors_button = ttk.Button(monitor_buttons_frame, text="🎨 Цвета", 
                                       command=self.open_color_settings)
        self.colors_button.pack(side=tk.LEFT, padx=5)
        
        # Кнопка выбора JSON файла
        self.select_json_button = ttk.Button(monitor_buttons_frame, text="📂 Load JSON", 
                                            command=self.select_json_file)
        self.select_json_button.pack(side=tk.LEFT, padx=5)
        
        # Панель выбора видимости бирж
        visibility_frame = ttk.LabelFrame(main_frame, text="Exchange Visibility", padding="10")
        visibility_frame.grid(row=1, column=0, columnspan=3, sticky=(tk.W, tk.E), pady=10)
        
        ttk.Label(visibility_frame, text="Select which exchanges to show:", 
                 font=('Arial', 9)).pack(side=tk.LEFT, padx=(0, 10))
        
        ttk.Checkbutton(visibility_frame, text="MEXC", 
                       variable=self.exchange_visibility['mexc']).pack(side=tk.LEFT, padx=5)
        ttk.Checkbutton(visibility_frame, text="Binance", 
                       variable=self.exchange_visibility['binance']).pack(side=tk.LEFT, padx=5)
        ttk.Checkbutton(visibility_frame, text="Bybit", 
                       variable=self.exchange_visibility['bybit']).pack(side=tk.LEFT, padx=5)
        ttk.Checkbutton(visibility_frame, text="OKX", 
                       variable=self.exchange_visibility['okx']).pack(side=tk.LEFT, padx=5)
        ttk.Checkbutton(visibility_frame, text="Bitget", 
                       variable=self.exchange_visibility['bitget']).pack(side=tk.LEFT, padx=5)
        ttk.Checkbutton(visibility_frame, text="Gate", 
                       variable=self.exchange_visibility['gate']).pack(side=tk.LEFT, padx=5)
        ttk.Checkbutton(visibility_frame, text="BingX", 
                       variable=self.exchange_visibility['bingx']).pack(side=tk.LEFT, padx=5)
        ttk.Checkbutton(visibility_frame, text="DEX", 
                       variable=self.exchange_visibility['dex']).pack(side=tk.LEFT, padx=5)
        
        # Панель фильтров для таблицы
        filter_frame = ttk.LabelFrame(main_frame, text="Table Filters", padding="10")
        filter_frame.grid(row=2, column=0, columnspan=3, sticky=(tk.W, tk.E), pady=5)
        
        # Переключатель "Только со спредом"
        show_spread_check = ttk.Checkbutton(filter_frame, text="Show only tokens with spread >", 
                                           variable=self.show_only_with_spread,
                                           command=self.update_spread_table)
        show_spread_check.pack(side=tk.LEFT, padx=5)
        
        # Поле ввода минимального спреда
        min_spread_spinbox = ttk.Spinbox(filter_frame, from_=0.0, to=100.0, increment=0.5,
                                        textvariable=self.min_spread_filter, width=8,
                                        command=self.update_spread_table)
        min_spread_spinbox.pack(side=tk.LEFT, padx=5)
        ttk.Label(filter_frame, text="%").pack(side=tk.LEFT)
        
        ttk.Checkbutton(
            filter_frame,
            text="Allow tokens on hidden exchanges",
            variable=self.include_hidden_exchange_tokens,
            command=self.update_spread_table
        ).pack(side=tk.LEFT, padx=10)
        
        # Разделитель
        ttk.Separator(filter_frame, orient='vertical').pack(side=tk.LEFT, fill='y', padx=15)
        
        # Ограничение количества строк
        ttk.Label(filter_frame, text="Max rows:").pack(side=tk.LEFT, padx=(0, 5))
        max_rows_spinbox = ttk.Spinbox(filter_frame, from_=50, to=1000, increment=50,
                                       textvariable=self.max_rows_display, width=8,
                                       command=self.update_spread_table)
        max_rows_spinbox.pack(side=tk.LEFT, padx=5)
        
        # Разделитель
        ttk.Separator(filter_frame, orient='vertical').pack(side=tk.LEFT, fill='y', padx=15)
        
        # Поиск по имени токена
        ttk.Label(filter_frame, text="Search:").pack(side=tk.LEFT, padx=(0, 5))
        search_entry = ttk.Entry(filter_frame, textvariable=self.search_filter, width=15)
        search_entry.pack(side=tk.LEFT, padx=5)
        search_entry.bind('<KeyRelease>', lambda e: self.update_spread_table())
        
        # Кнопка "Показать все"
        ttk.Button(filter_frame, text="Show All", 
                  command=self.show_all_tokens).pack(side=tk.LEFT, padx=15)
        
        # Метка с количеством отображаемых/всего токенов
        self.tokens_count_label = ttk.Label(filter_frame, text="Showing: 0 / 0", 
                                           font=('Arial', 9), foreground='gray')
        self.tokens_count_label.pack(side=tk.LEFT, padx=10)
        
        # Панель мониторинга спредов в реальном времени
        spread_frame = ttk.LabelFrame(main_frame, text="Real-time Spreads Monitor", padding="10")
        spread_frame.grid(row=3, column=0, columnspan=3, sticky=(tk.W, tk.E, tk.N, tk.S), pady=10)
        spread_frame.columnconfigure(0, weight=1)
        spread_frame.rowconfigure(1, weight=1)

        # Информационная строка
        spread_buttons_frame = ttk.Frame(spread_frame)
        spread_buttons_frame.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        spread_buttons_frame.columnconfigure(0, weight=1)

        ttk.Label(spread_buttons_frame, text="💡 Click on any row to open chart and copy ticker to clipboard", 
                 font=('Arial', 9), foreground='gray').grid(row=0, column=0, sticky=tk.W)

        # Создаем Treeview для отображения спредов
        columns = ('Token', 'Chain', 'MEXC', 'Binance', 'Bybit', 'OKX', 'Bitget', 'Gate', 'BingX', 'DEX Price', 'Spread %')
        self.spread_tree = ttk.Treeview(spread_frame, columns=columns, show='headings')
        
        # Настройка колонок
        self.spread_tree.heading('Token', text='Token')
        self.spread_tree.heading('Chain', text='Chain')
        self.spread_tree.heading('MEXC', text='MEXC')
        self.spread_tree.heading('Binance', text='Binance')
        self.spread_tree.heading('Bybit', text='Bybit')
        self.spread_tree.heading('OKX', text='OKX')
        self.spread_tree.heading('Bitget', text='Bitget')
        self.spread_tree.heading('Gate', text='Gate')
        self.spread_tree.heading('BingX', text='BingX')
        self.spread_tree.heading('DEX Price', text='DEX Price')
        self.spread_tree.heading('Spread %', text='Spread % (sorted by abs value)')
        
        # Ширина колонок
        self.spread_tree.column('Token', width=100)
        self.spread_tree.column('Chain', width=70)
        self.spread_tree.column('MEXC', width=90)
        self.spread_tree.column('Binance', width=90)
        self.spread_tree.column('Bybit', width=90)
        self.spread_tree.column('OKX', width=90)
        self.spread_tree.column('Bitget', width=90)
        self.spread_tree.column('Gate', width=90)
        self.spread_tree.column('BingX', width=90)
        self.spread_tree.column('DEX Price', width=90)
        self.spread_tree.column('Spread %', width=80)
        
        # Скроллбар для таблицы
        scrollbar = ttk.Scrollbar(spread_frame, orient=tk.VERTICAL, command=self.spread_tree.yview)
        self.spread_tree.configure(yscrollcommand=scrollbar.set)

        # Размещение элементов
        self.spread_tree.grid(row=1, column=0, sticky="nsew")
        scrollbar.grid(row=1, column=1, sticky="ns")

        # Хранение соответствий токенов и элементов таблицы для дифф-обновлений
        self.spread_tree_items = {}
        
        # Привязка одинарного и двойного клика для открытия графика
        self.spread_tree.bind('<Button-1>', self.on_spread_table_single_click)
        self.spread_tree.bind('<Double-1>', self.on_spread_table_double_click)
        
        # Инициализируем таблицу токенами
        self.update_spread_table()
        
        # Статус
        self.status_label = ttk.Label(main_frame, text="Ready to start chart", 
                                     font=('Arial', 10))
        self.status_label.grid(row=4, column=0, columnspan=3, pady=10)
        
        # Привязка Enter к комбобоксу
        # Горячая клавиша обновления
        self.root.bind('<F5>', lambda e: self.refresh_tokens())
    
        
    
    def zoom_in(self, chart):
        """Приближение графика"""
        try:
            xlim = chart.ax.get_xlim()
            ylim = chart.ax.get_ylim()
            
            # Уменьшаем диапазон на 20%
            x_center = (xlim[0] + xlim[1]) / 2
            y_center = (ylim[0] + ylim[1]) / 2
            x_range = (xlim[1] - xlim[0]) * 0.8
            y_range = (ylim[1] - ylim[0]) * 0.8
            
            new_xlim = [x_center - x_range/2, x_center + x_range/2]
            new_ylim = [y_center - y_range/2, y_center + y_range/2]
            
            chart.ax.set_xlim(new_xlim)
            chart.ax.set_ylim(new_ylim)
            
            # Устанавливаем флаг ручного управления
            chart.manual_zoom = True
            chart.manual_xlim = new_xlim
            chart.manual_ylim = new_ylim
            
            chart.fig.canvas.draw()
        except Exception as e:
            logger.error(f"Error zooming in: {e}")
    
    def zoom_out(self, chart):
        """Отдаление графика"""
        try:
            xlim = chart.ax.get_xlim()
            ylim = chart.ax.get_ylim()
            
            # Увеличиваем диапазон на 25%
            x_center = (xlim[0] + xlim[1]) / 2
            y_center = (ylim[0] + ylim[1]) / 2
            x_range = (xlim[1] - xlim[0]) * 1.25
            y_range = (ylim[1] - ylim[0]) * 1.25
            
            new_xlim = [x_center - x_range/2, x_center + x_range/2]
            new_ylim = [y_center - y_range/2, y_center + y_range/2]
            
            chart.ax.set_xlim(new_xlim)
            chart.ax.set_ylim(new_ylim)
            
            # Устанавливаем флаг ручного управления
            chart.manual_zoom = True
            chart.manual_xlim = new_xlim
            chart.manual_ylim = new_ylim
            
            chart.fig.canvas.draw()
        except Exception as e:
            logger.error(f"Error zooming out: {e}")
    
    def reset_zoom(self, chart):
        """Сброс масштаба к автоматическому"""
        try:
            chart.reset_zoom()
        except Exception as e:
            logger.error(f"Error resetting zoom: {e}")
    
    def update_spread_table_spacing(self, chart, value, spacing_type):
        """Обновление отступов таблички спредов"""
        try:
            value = float(value)
            
            if spacing_type == 'vertical':
                chart.spread_table_base_v_spacing = value
                chart.spread_table_vertical_spacing = value
            elif spacing_type == 'horizontal':
                chart.spread_table_h_offset_multiplier = value
            
            # Обновляем позиции всех элементов таблички
            char_width = 0.0095
            
            for i, (text_elem1, text_elem2) in enumerate(chart.spread_table_texts):
                # Обновляем позиции с новыми отступами
                y_position = 0.02 + (i * chart.spread_table_vertical_spacing)
                text_elem1.set_position((0.02, y_position))
                
                # Вторая часть текста с учетом горизонтального отступа
                x_offset = 0.02 + (chart.spread_table_h_offset_multiplier * char_width)
                text_elem2.set_position((x_offset, y_position))
            
            chart.fig.canvas.draw()
        except Exception as e:
            logger.error(f"Error updating spread table spacing: {e}")
    
    def stop_chart(self, chart, window):
        """Остановка графика"""
        try:
            logger.info(f"Stopping chart: {chart}")
            chart.stop()
            
            # Удаляем из списка активных графиков
            self.charts = [(c, w) for c, w in self.charts if w != window]
            
            # Закрываем окно
            window.destroy()
            
            self.status_label.config(text="Chart stopped")
            logger.info("Chart stopped successfully")
        except Exception as e:
            logger.error(f"Error stopping chart: {e}")
            messagebox.showerror("Error", f"Error stopping chart: {str(e)}")
    
    def reconnect_all_bitget_charts(self):
        """Переподключение Bitget WebSocket для всех активных графиков"""
        try:
            reconnected_count = 0
            for chart, window in self.charts:
                if hasattr(chart, 'reconnect_bitget'):
                    chart.reconnect_bitget()
                    reconnected_count += 1
                    logger.info(f"Reconnected Bitget for chart: {chart.current_symbol}")
            
            if reconnected_count > 0:
                messagebox.showinfo("Bitget Reconnection", 
                                  f"Reconnected Bitget WebSocket for {reconnected_count} chart(s)")
                logger.info(f"Successfully reconnected {reconnected_count} Bitget connections")
            else:
                messagebox.showinfo("Bitget Reconnection", 
                                  "No active charts found to reconnect")
        except Exception as e:
            logger.error(f"Error reconnecting Bitget charts: {e}")
            messagebox.showerror("Error", f"Error reconnecting Bitget: {str(e)}")
    
    def create_chart_sliders(self, parent_frame, chart):
        """Создание ползунков для управления графиком с организацией по вкладкам"""
        # Инициализируем переменные для ползунков
        chart.slider_vars = {}
        chart.slider_labels = {}  # Для отображения значений
        
        # Настройки по умолчанию (можно изменить)
        default_values = {
            # Основные настройки из chart_settings.json
            'line_opacity': 0.9,
            'line_width': 1.28125,
            'marker_size': 8.0,
            'fill_opacity': 0.2,
            'font_size': 8.0,
            'grid_alpha': 0.2,
            'animation_speed': 100.0,
            'y_margin': 0.5,
            'spread_brightness': 1.0,
            'x_margin': 0.0,
            'title_size': 16.0,
            'legend_size': 11.0,
            'axis_label_size': 12.0,
            'tick_size': 10.0,
            'line_style_alpha': 0.8,
            'background_alpha': 0.1,
            'border_width': 1.0,
            'data_point_size': 6.0,
            'trend_line_width': 2.0,
            'volume_alpha': 0.3,
            
            # Цвета CEX линии
            'cex_color_red': 0.0,
            'cex_color_green': 1.0,
            'cex_color_blue': 0.0,
            
            # Цвета DEX линии
            'dex_color_red': 1.0,
            'dex_color_green': 0.0,
            'dex_color_blue': 0.0,
            
            # Настройки сетки
            'grid_line_width': 0.5,
            'grid_line_style': 0.0,
            
            # Цвета границ
            'spine_color_red': 1.0,
            'spine_color_green': 1.0,
            'spine_color_blue': 1.0,
            
            # Цвета текста
            'text_color_red': 1.0,
            'text_color_green': 1.0,
            'text_color_blue': 1.0,
            
            # Настройки маркеров
            'marker_edge_width': 2.0,
            'marker_alpha': 1.0,
            
            # Цвета заливки
            'fill_color_red': 0.0,
            'fill_color_green': 1.0,
            'fill_color_blue': 0.0,
            
            # Цвета заголовка
            'title_color_red': 1.0,
            'title_color_green': 1.0,
            'title_color_blue': 1.0,
            
            # Цвета таблицы (UI)
            'table_bg_red': 0.0,
            'table_bg_green': 0.0,
            'table_bg_blue': 0.0,
            'table_text_red': 1.0,
            'table_text_green': 1.0,
            'table_text_blue': 1.0,
            
            # Настройки легенды
            'legend_alpha': 0.8,
            'legend_frame_width': 1.0,
            
            # Настройки делений
            'axis_ticks_length': 4.0,
            'axis_ticks_width': 1.0,
            'axis_ticks_direction': 0.0,
            'minor_ticks_alpha': 0.3,
            'major_ticks_alpha': 1.0,
            'tick_label_pad': 3.0,
            'axis_label_pad': 10.0,
            'title_pad': 20.0,
            'legend_pad': 0.0,
            
            # Размеры элементов из chart_settings.json
            'figure_width': 6.375,
            'figure_height': 4.0,
            'figure_dpi': 100.0,
            'chart_area_width': 0.67,
            'chart_area_height': 0.7,
            'legend_box_width': 0.15,
            'legend_box_height': 0.1,
            'title_box_width': 0.8,
            'title_box_height': 0.05,
            'axis_label_box_width': 0.1,
            'axis_label_box_height': 0.05,
            'tick_label_box_width': 0.08,
            'tick_label_box_height': 0.03,
            'marker_box_size': 0.01,
            'grid_cell_width': 0.1,
            'grid_cell_height': 0.1,
            'spread_box_width': 0.12,
            'spread_box_height': 0.04,
            'price_label_width': 0.07916666666666666,
            'price_label_height': 0.03,
            'volume_bar_width': 0.8,
            'volume_bar_height': 0.2,
            'trend_line_box_width': 0.1,
            'trend_line_box_height': 0.02,
            'background_box_width': 1.0,
            'background_box_height': 1.0,
            'border_box_width': 0.02,
            'border_box_height': 0.02,
            'guide_line_width': 0.3,
            'guide_line_height': 0.01,
            'badge_width': 0.11,
            'badge_height': 0.02,
            'progress_bar_width': 0.2,
            'progress_bar_height': 0.01,
            'status_text_width': 0.15,
            'status_text_height': 0.02,
            'time_label_width': 0.1,
            'time_label_height': 0.02,
            'spread_arrow_width': 0.05,
            'spread_arrow_height': 0.02,
            'price_change_width': 0.08,
            'price_change_height': 0.02,
            'volume_text_width': 0.06,
            'volume_text_height': 0.02,
            'axis_arrow_width': 0.02,
            'axis_arrow_height': 0.01,
            'grid_major_width': 0.8,
            'grid_major_height': 0.01,
            'grid_minor_width': 0.4,
            'grid_minor_height': 0.005,
            'tick_major_width': 0.01,
            'tick_major_height': 0.02,
            'tick_minor_width': 0.005,
            'tick_minor_height': 0.01,
            'spine_width': 0.01,
            'spine_height': 0.8,
            'corner_radius': 0.01,
            'shadow_width': 0.02,
            'shadow_height': 0.02,
            'glow_width': 0.05,
            'glow_height': 0.05,
            'highlight_width': 0.1,
            'highlight_height': 0.05,
            'selection_box_width': 0.2,
            'selection_box_height': 0.1,
            'zoom_box_width': 0.15,
            'zoom_box_height': 0.08,
            'pan_handle_width': 0.03,
            'pan_handle_height': 0.03,
            'scroll_bar_width': 0.02,
            'scroll_bar_height': 0.1,
            'resize_handle_width': 0.02,
            'resize_handle_height': 0.02,
            'close_button_width': 0.02,
            'close_button_height': 0.02,
            'minimize_button_width': 0.02,
            'minimize_button_height': 0.01,
            'maximize_button_width': 0.02,
            'maximize_button_height': 0.02,
            'menu_bar_width': 0.8,
            'menu_bar_height': 0.03,
            'toolbar_width': 0.6,
            'toolbar_height': 0.04,
            'status_bar_width': 0.8,
            'status_bar_height': 0.02,
            'side_panel_width': 0.2,
            'side_panel_height': 0.8,
            'bottom_panel_width': 0.8,
            'bottom_panel_height': 0.15,
            'top_panel_width': 0.8,
            'top_panel_height': 0.1,
            'left_panel_width': 0.15,
            'left_panel_height': 0.8,
            'right_panel_width': 0.15,
            'right_panel_height': 0.8,
            'center_panel_width': 0.7,
            'center_panel_height': 0.7,
            'overlay_width': 0.8,
            'overlay_height': 0.8,
            'popup_width': 0.3,
            'popup_height': 0.2,
            'dialog_width': 0.4,
            'dialog_height': 0.3,
            'modal_width': 0.5,
            'modal_height': 0.4,
            'tooltip_width': 0.15,
            'tooltip_height': 0.05,
            'notification_width': 0.25,
            'notification_height': 0.08,
            'progress_indicator_width': 0.1,
            'progress_indicator_height': 0.01,
            'loading_spinner_width': 0.05,
            'loading_spinner_height': 0.05,
            'error_message_width': 0.3,
            'error_message_height': 0.1,
            'success_message_width': 0.25,
            'success_message_height': 0.08,
            'warning_message_width': 0.28,
            'warning_message_height': 0.09,
            'info_message_width': 0.2,
            'info_message_height': 0.06,
            'debug_panel_width': 0.4,
            'debug_panel_height': 0.3,
            'console_width': 0.6,
            'console_height': 0.4,
            'log_viewer_width': 0.5,
            'log_viewer_height': 0.5,
            'settings_panel_width': 0.35,
            'settings_panel_height': 0.6,
            'preferences_width': 0.4,
            'preferences_height': 0.7,
            'about_dialog_width': 0.3,
            'about_dialog_height': 0.4,
            'help_panel_width': 0.45,
            'help_panel_height': 0.55,
            'tutorial_overlay_width': 0.6,
            'tutorial_overlay_height': 0.5,
            'welcome_screen_width': 0.7,
            'welcome_screen_height': 0.6,
            'splash_screen_width': 0.4,
            'splash_screen_height': 0.3,
            'loading_screen_width': 0.5,
            'loading_screen_height': 0.4,
            'error_screen_width': 0.6,
            'error_screen_height': 0.5,
            'main_window_width': 1.0,
            'main_window_height': 1.0,
            'chart_window_width': 0.8,
            'chart_window_height': 0.8,
            'control_panel_width': 0.25,
            'control_panel_height': 0.9,
            'data_panel_width': 0.3,
            'data_panel_height': 0.7,
            'analysis_panel_width': 0.35,
            'analysis_panel_height': 0.6,
            'trading_panel_width': 0.1,
            'trading_panel_height': 0.8,
            'portfolio_panel_width': 0.32,
            'portfolio_panel_height': 0.75,
            'news_panel_width': 0.4,
            'news_panel_height': 0.5,
            'alerts_panel_width': 0.3,
            'alerts_panel_height': 0.6,
            'history_panel_width': 0.45,
            'history_panel_height': 0.7,
            'favorites_panel_width': 0.25,
            'favorites_panel_height': 0.8,
            'watchlist_panel_width': 0.3,
            'watchlist_panel_height': 0.9,
            'market_panel_width': 0.5,
            'market_panel_height': 0.6,
            'orderbook_panel_width': 0.35,
            'orderbook_panel_height': 0.7,
            'trades_panel_width': 0.4,
            'trades_panel_height': 0.5,
            'depth_panel_width': 0.38,
            'depth_panel_height': 0.65,
            'volume_panel_width': 0.3,
            'volume_panel_height': 0.4,
            'indicators_panel_width': 0.32,
            'indicators_panel_height': 0.8,
            'tools_panel_width': 0.28,
            'tools_panel_height': 0.7,
            'drawing_panel_width': 0.25,
            'drawing_panel_height': 0.6,
            'measurement_panel_width': 0.3,
            'measurement_panel_height': 0.5,
            'annotation_panel_width': 0.35,
            'annotation_panel_height': 0.55,
            'export_panel_width': 0.4,
            'export_panel_height': 0.45,
            'import_panel_width': 0.42,
            'import_panel_height': 0.48,
            'backup_panel_width': 0.38,
            'backup_panel_height': 0.52,
            'restore_panel_width': 0.4,
            'restore_panel_height': 0.5,
            'sync_panel_width': 0.35,
            'sync_panel_height': 0.4,
            'update_panel_width': 0.3,
            'update_panel_height': 0.35,
            'install_panel_width': 0.45,
            'install_panel_height': 0.6,
            'uninstall_panel_width': 0.4,
            'uninstall_panel_height': 0.55,
            'config_panel_width': 0.5,
            'config_panel_height': 0.7,
            'advanced_panel_width': 0.6,
            'advanced_panel_height': 0.8,
            'expert_panel_width': 0.7,
            'expert_panel_height': 0.9,
            'developer_panel_width': 0.8,
            'developer_panel_height': 1.0,
            'admin_panel_width': 0.9,
            'admin_panel_height': 1.0,
            'user_panel_width': 0.3,
            'user_panel_height': 0.6,
            'profile_panel_width': 0.35,
            'profile_panel_height': 0.65,
            'account_panel_width': 0.4,
            'account_panel_height': 0.7,
            'security_panel_width': 0.45,
            'security_panel_height': 0.75,
            'privacy_panel_width': 0.5,
            'privacy_panel_height': 0.8,
            'permissions_panel_width': 0.55,
            'permissions_panel_height': 0.85,
            'subscription_panel_width': 0.6,
            'subscription_panel_height': 0.9,
            'billing_panel_width': 0.65,
            'billing_panel_height': 0.95,
            'payment_panel_width': 0.7,
            'payment_panel_height': 1.0,
            'invoice_panel_width': 0.75,
            'invoice_panel_height': 1.0,
            'receipt_panel_width': 0.8,
            'receipt_panel_height': 1.0,
            'statement_panel_width': 0.85,
            'statement_panel_height': 1.0,
            'report_panel_width': 0.9,
            'report_panel_height': 1.0,
            'analytics_panel_width': 0.95,
            'analytics_panel_height': 1.0,
            'dashboard_panel_width': 1.0,
            'dashboard_panel_height': 1.0,
            
            # Цвета фона
            'figure_edge_color_red': 0.0,
            'figure_edge_color_green': 0.0,
            'figure_edge_color_blue': 0.0,
            'figure_face_color_red': 0.0,
            'figure_face_color_green': 0.0,
            'figure_face_color_blue': 0.0,
            
            # Настройки subplot
            'subplot_adjust_left': 0.1,
            'subplot_adjust_right': 0.9,
            'subplot_adjust_top': 0.9,
            'subplot_adjust_bottom': 0.1,
            'subplot_adjust_wspace': 0.2,
            'subplot_adjust_hspace': 0.2
        }
        
        # Загружаем сохраненные настройки из файла и перезаписываем default_values
        try:
            if os.path.exists('chart_settings.json'):
                with open('chart_settings.json', 'r', encoding='utf-8') as f:
                    saved_settings = json.load(f)
                    # Обновляем только те значения, которые есть в сохраненном файле
                    for key, value in saved_settings.items():
                        if key in default_values:
                            default_values[key] = value
                    # Загружаем дополнительные настройки (не slider)
                    if 'fill_enabled' in saved_settings and hasattr(chart, 'fill_enabled'):
                        chart.fill_enabled = saved_settings['fill_enabled']
                        logger.info(f"Loaded fill_enabled from settings: {chart.fill_enabled}")
                    logger.info(f"Loaded {len(saved_settings)} settings from chart_settings.json")
        except Exception as e:
            logger.error(f"Error loading chart settings: {e}")
        
        # Создаем систему вкладок для организации ползунков
        notebook = ttk.Notebook(parent_frame)
        notebook.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        
        # Вкладка 1: Основные настройки
        basic_frame = ttk.Frame(notebook)
        notebook.add(basic_frame, text="🎨 Основные")
        
        # Вкладка 2: Цвета
        colors_frame = ttk.Frame(notebook)
        notebook.add(colors_frame, text="🌈 Цвета")
        
        # Вкладка 3: Размеры элементов
        sizes_frame = ttk.Frame(notebook)
        notebook.add(sizes_frame, text="📏 Размеры")
        
        # Вкладка 4: Размеры панелей
        panels_frame = ttk.Frame(notebook)
        notebook.add(panels_frame, text="🖼️ Панели")
        
        # Вкладка 5: Размеры окон
        windows_frame = ttk.Frame(notebook)
        notebook.add(windows_frame, text="🪟 Окна")
        
        # Вкладка 6: Размеры сообщений
        messages_frame = ttk.Frame(notebook)
        notebook.add(messages_frame, text="💬 Сообщения")
        
        # Вкладка 7: Размеры торговых элементов
        trading_frame = ttk.Frame(notebook)
        notebook.add(trading_frame, text="📈 Торговля")
        
        # Вкладка 8: Размеры системных элементов
        system_frame = ttk.Frame(notebook)
        notebook.add(system_frame, text="⚙️ Система")
        
        # === ВКЛАДКА 1: ОСНОВНЫЕ НАСТРОЙКИ ===
        self.create_basic_sliders(basic_frame, chart, default_values)
        
        # === ВКЛАДКА 2: ЦВЕТА ===
        self.create_color_sliders(colors_frame, chart, default_values)
        
        # === ВКЛАДКА 3: РАЗМЕРЫ ЭЛЕМЕНТОВ ===
        self.create_size_sliders(sizes_frame, chart, default_values)
        
        # === ВКЛАДКА 4: РАЗМЕРЫ ПАНЕЛЕЙ ===
        self.create_panel_sliders(panels_frame, chart, default_values)
        
        # === ВКЛАДКА 5: РАЗМЕРЫ ОКОН ===
        self.create_window_sliders(windows_frame, chart, default_values)
        
        # === ВКЛАДКА 6: РАЗМЕРЫ СООБЩЕНИЙ ===
        self.create_message_sliders(messages_frame, chart, default_values)
        
        # === ВКЛАДКА 7: РАЗМЕРЫ ТОРГОВЫХ ЭЛЕМЕНТОВ ===
        self.create_trading_sliders(trading_frame, chart, default_values)
        
        # === ВКЛАДКА 8: РАЗМЕРЫ СИСТЕМНЫХ ЭЛЕМЕНТОВ ===
        self.create_system_sliders(system_frame, chart, default_values)
        
        # Кнопки управления (внизу всех вкладок)
        buttons_frame = ttk.Frame(parent_frame)
        buttons_frame.pack(fill=tk.X, pady=10)
        
        # Кнопка сброса всех настроек
        reset_button = ttk.Button(buttons_frame, text="🔄 Reset All Settings", 
                                 command=lambda: self.reset_all_sliders(chart))
        reset_button.pack(side=tk.LEFT, padx=5)
        
        # Кнопка сохранения настроек
        save_button = ttk.Button(buttons_frame, text="💾 Save Settings", 
                                command=lambda: self.save_slider_settings(chart))
        save_button.pack(side=tk.LEFT, padx=5)
        
        # Кнопка загрузки настроек
        load_button = ttk.Button(buttons_frame, text="📁 Load Settings", 
                                command=lambda: self.load_slider_settings(chart))
        load_button.pack(side=tk.LEFT, padx=5)
        
        # Применяем настройки по умолчанию сразу после создания слайдеров
        self.apply_default_settings(chart)
    
    def apply_default_settings(self, chart):
        """Применение настроек по умолчанию к графику"""
        try:
            # Применяем все настройки по умолчанию
            self.update_line_opacity(chart)
            self.update_line_width(chart)
            self.update_marker_size(chart)
            self.update_fill_opacity(chart)
            self.update_font_size(chart)
            self.update_grid_alpha(chart)
            self.update_title_size(chart)
            self.update_y_margin(chart)
            self.update_x_margin(chart)
            self.update_axis_label_size(chart)
            self.update_tick_size(chart)
            self.update_animation_speed(chart)
            self.update_spread_brightness(chart)
            self.update_line_style_alpha(chart)
            self.update_background_alpha(chart)
            self.update_border_width(chart)
            self.update_data_point_size(chart)
            self.update_trend_line_width(chart)
            self.update_volume_alpha(chart)
            # Цвета
            self.update_cex_color(chart)
            self.update_dex_color(chart)
            self.update_grid_line_width(chart)
            self.update_grid_line_style(chart)
            self.update_spine_color(chart)
            self.update_text_color(chart)
            self.update_marker_edge_width(chart)
            self.update_marker_alpha(chart)
            self.update_fill_color(chart)
            self.update_title_color(chart)
            self.update_table_bg_color(chart)
            self.update_table_text_color(chart)
            # Размеры
            self.update_axis_ticks_length(chart)
            self.update_axis_ticks_width(chart)
            self.update_axis_ticks_direction(chart)
            self.update_minor_ticks_alpha(chart)
            self.update_major_ticks_alpha(chart)
            self.update_tick_label_pad(chart)
            self.update_axis_label_pad(chart)
            self.update_title_pad(chart)
            # Функции размеров
            self.update_figure_width(chart)
            self.update_figure_height(chart)
            self.update_chart_area_width(chart)
            self.update_title_box_width(chart)
            self.update_marker_box_size(chart)
            self.update_grid_cell_width(chart)
            self.update_grid_cell_height(chart)
            self.update_grid_major_width(chart)
            self.update_side_panel_width(chart)
            self.update_bottom_panel_height(chart)
            self.update_top_panel_height(chart)
            self.update_trading_panel_width(chart)
            self.update_portfolio_panel_width(chart)
            self.update_orderbook_panel_width(chart)
            self.update_main_window_width(chart)
            self.update_chart_window_width(chart)
            self.update_control_panel_width(chart)
            self.update_dialog_width(chart)
            self.update_modal_width(chart)
            self.update_popup_width(chart)
            self.update_notification_width(chart)
            self.update_tooltip_width(chart)
            self.update_success_message_width(chart)
            self.update_error_message_width(chart)
            self.update_warning_message_width(chart)
            self.update_info_message_width(chart)
            self.update_spread_box_width(chart)
            self.update_price_label_width(chart)
            self.update_volume_bar_width(chart)
            self.update_trend_line_box_width(chart)
            self.update_badge_width(chart)  # Это применит badge_width = 0.11
            self.update_progress_bar_width(chart)
            self.update_menu_bar_width(chart)
            self.update_toolbar_width(chart)
            self.update_status_bar_width(chart)
            self.update_close_button_width(chart)
            self.update_minimize_button_width(chart)
            self.update_maximize_button_width(chart)
            
            logger.info("Default settings applied to chart")
        except Exception as e:
            # Settings error (normal)
            pass
    
    def create_basic_sliders(self, parent_frame, chart, default_values):
        """Создание ползунков основных настроек"""
        # Создаем ScrollableFrame для прокрутки
        canvas = tk.Canvas(parent_frame)
        scrollbar = ttk.Scrollbar(parent_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Основные настройки линий
        row1 = ttk.Frame(scrollable_frame)
        row1.pack(fill=tk.X, pady=5)
        self.create_slider_with_value(row1, "Line Opacity:", 'line_opacity', 0.1, 1.0, 
                                    default_values['line_opacity'], chart, self.update_line_opacity)
        self.create_slider_with_value(row1, "Line Width:", 'line_width', 0.5, 8.0, 
                                    default_values['line_width'], chart, self.update_line_width)
        self.create_slider_with_value(row1, "Marker Size:", 'marker_size', 2.0, 20.0, 
                                    default_values['marker_size'], chart, self.update_marker_size)
        
        # Настройки текста и сетки
        row2 = ttk.Frame(scrollable_frame)
        row2.pack(fill=tk.X, pady=5)
        self.create_slider_with_value(row2, "Font Size:", 'font_size', 6.0, 20.0, 
                                    default_values['font_size'], chart, self.update_font_size)
        self.create_slider_with_value(row2, "Grid Alpha:", 'grid_alpha', 0.0, 1.0, 
                                    default_values['grid_alpha'], chart, self.update_grid_alpha)
        self.create_slider_with_value(row2, "Title Size:", 'title_size', 8.0, 24.0, 
                                    default_values['title_size'], chart, self.update_title_size)
        
        # Настройки осей
        row3 = ttk.Frame(scrollable_frame)
        row3.pack(fill=tk.X, pady=5)
        self.create_slider_with_value(row3, "Y Margin:", 'y_margin', 0.0, 1.0, 
                                    default_values['y_margin'], chart, self.update_y_margin)
        self.create_slider_with_value(row3, "X Margin:", 'x_margin', 0.0, 0.5, 
                                    default_values['x_margin'], chart, self.update_x_margin)
        self.create_slider_with_value(row3, "Animation Speed:", 'animation_speed', 10.0, 200.0, 
                                    default_values['animation_speed'], chart, self.update_animation_speed)
        
        # Дополнительные настройки
        row4 = ttk.Frame(scrollable_frame)
        row4.pack(fill=tk.X, pady=5)
        # self.create_slider_with_value(row4, "Fill Opacity:", 'fill_opacity', 0.0, 0.8, 
        #                             default_values['fill_opacity'], chart, self.update_fill_opacity)  # Отключено
        self.create_slider_with_value(row4, "Background Alpha:", 'background_alpha', 0.0, 0.5, 
                                    default_values['background_alpha'], chart, self.update_background_alpha)
        self.create_slider_with_value(row4, "Border Width:", 'border_width', 0.5, 3.0, 
                                    default_values['border_width'], chart, self.update_border_width)
        
        # Чекбокс для fill_between (отключен по умолчанию для производительности)
        row5 = ttk.Frame(scrollable_frame)
        row5.pack(fill=tk.X, pady=10)
        fill_enabled_var = tk.BooleanVar(value=chart.fill_enabled if hasattr(chart, 'fill_enabled') else False)
        fill_checkbox = ttk.Checkbutton(
            row5,
            text="Enable Fill Between (может снизить производительность)",
            variable=fill_enabled_var,
            command=lambda: self.toggle_fill_between(chart, fill_enabled_var.get())
        )
        fill_checkbox.pack(side=tk.LEFT, padx=10)
        # Сохраняем переменную для обновления при загрузке настроек
        chart.fill_enabled_var = fill_enabled_var
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
    
    def create_color_sliders(self, parent_frame, chart, default_values):
        """Создание ползунков цветов"""
        canvas = tk.Canvas(parent_frame)
        scrollbar = ttk.Scrollbar(parent_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Цвета CEX линии
        row1 = ttk.Frame(scrollable_frame)
        row1.pack(fill=tk.X, pady=5)
        ttk.Label(row1, text="CEX Line Colors:", font=("Arial", 10, "bold")).pack()
        row1_cex = ttk.Frame(scrollable_frame)
        row1_cex.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row1_cex, "CEX Red:", 'cex_color_red', 0.0, 1.0, 
                                    default_values['cex_color_red'], chart, self.update_cex_color)
        self.create_slider_with_value(row1_cex, "CEX Green:", 'cex_color_green', 0.0, 1.0, 
                                    default_values['cex_color_green'], chart, self.update_cex_color)
        self.create_slider_with_value(row1_cex, "CEX Blue:", 'cex_color_blue', 0.0, 1.0, 
                                    default_values['cex_color_blue'], chart, self.update_cex_color)
        
        # Цвета DEX линии
        row2 = ttk.Frame(scrollable_frame)
        row2.pack(fill=tk.X, pady=5)
        ttk.Label(row2, text="DEX Line Colors:", font=("Arial", 10, "bold")).pack()
        row2_dex = ttk.Frame(scrollable_frame)
        row2_dex.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row2_dex, "DEX Red:", 'dex_color_red', 0.0, 1.0, 
                                    default_values['dex_color_red'], chart, self.update_dex_color)
        self.create_slider_with_value(row2_dex, "DEX Green:", 'dex_color_green', 0.0, 1.0, 
                                    default_values['dex_color_green'], chart, self.update_dex_color)
        self.create_slider_with_value(row2_dex, "DEX Blue:", 'dex_color_blue', 0.0, 1.0, 
                                    default_values['dex_color_blue'], chart, self.update_dex_color)
        
        # Цвета границ
        row3 = ttk.Frame(scrollable_frame)
        row3.pack(fill=tk.X, pady=5)
        ttk.Label(row3, text="Border Colors:", font=("Arial", 10, "bold")).pack()
        row3_spine = ttk.Frame(scrollable_frame)
        row3_spine.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row3_spine, "Spine Red:", 'spine_color_red', 0.0, 1.0, 
                                    default_values['spine_color_red'], chart, self.update_spine_color)
        self.create_slider_with_value(row3_spine, "Spine Green:", 'spine_color_green', 0.0, 1.0, 
                                    default_values['spine_color_green'], chart, self.update_spine_color)
        self.create_slider_with_value(row3_spine, "Spine Blue:", 'spine_color_blue', 0.0, 1.0, 
                                    default_values['spine_color_blue'], chart, self.update_spine_color)
        
        # Цвета текста
        row4 = ttk.Frame(scrollable_frame)
        row4.pack(fill=tk.X, pady=5)
        ttk.Label(row4, text="Text Colors:", font=("Arial", 10, "bold")).pack()
        row4_text = ttk.Frame(scrollable_frame)
        row4_text.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row4_text, "Text Red:", 'text_color_red', 0.0, 1.0, 
                                    default_values['text_color_red'], chart, self.update_text_color)
        self.create_slider_with_value(row4_text, "Text Green:", 'text_color_green', 0.0, 1.0, 
                                    default_values['text_color_green'], chart, self.update_text_color)
        self.create_slider_with_value(row4_text, "Text Blue:", 'text_color_blue', 0.0, 1.0, 
                                    default_values['text_color_blue'], chart, self.update_text_color)
        
        # Цвета заливки
        row5 = ttk.Frame(scrollable_frame)
        row5.pack(fill=tk.X, pady=5)
        ttk.Label(row5, text="Fill Colors:", font=("Arial", 10, "bold")).pack()
        row5_fill = ttk.Frame(scrollable_frame)
        row5_fill.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row5_fill, "Fill Red:", 'fill_color_red', 0.0, 1.0, 
                                    default_values['fill_color_red'], chart, self.update_fill_color)
        self.create_slider_with_value(row5_fill, "Fill Green:", 'fill_color_green', 0.0, 1.0, 
                                    default_values['fill_color_green'], chart, self.update_fill_color)
        self.create_slider_with_value(row5_fill, "Fill Blue:", 'fill_color_blue', 0.0, 1.0, 
                                    default_values['fill_color_blue'], chart, self.update_fill_color)
        
        # Цвета заголовка
        row6 = ttk.Frame(scrollable_frame)
        row6.pack(fill=tk.X, pady=5)
        ttk.Label(row6, text="Title Colors:", font=("Arial", 10, "bold")).pack()
        row6_title = ttk.Frame(scrollable_frame)
        row6_title.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row6_title, "Title Red:", 'title_color_red', 0.0, 1.0, 
                                    default_values['title_color_red'], chart, self.update_title_color)
        self.create_slider_with_value(row6_title, "Title Green:", 'title_color_green', 0.0, 1.0, 
                                    default_values['title_color_green'], chart, self.update_title_color)
        self.create_slider_with_value(row6_title, "Title Blue:", 'title_color_blue', 0.0, 1.0, 
                                    default_values['title_color_blue'], chart, self.update_title_color)
        
        # Цвета таблицы (фон)
        row7 = ttk.Frame(scrollable_frame)
        row7.pack(fill=tk.X, pady=5)
        ttk.Label(row7, text="Table Background Colors:", font=("Arial", 10, "bold")).pack()
        row7_table_bg = ttk.Frame(scrollable_frame)
        row7_table_bg.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row7_table_bg, "BG Red:", 'table_bg_red', 0.0, 1.0, 
                                    default_values['table_bg_red'], chart, self.update_table_bg_color)
        self.create_slider_with_value(row7_table_bg, "BG Green:", 'table_bg_green', 0.0, 1.0, 
                                    default_values['table_bg_green'], chart, self.update_table_bg_color)
        self.create_slider_with_value(row7_table_bg, "BG Blue:", 'table_bg_blue', 0.0, 1.0, 
                                    default_values['table_bg_blue'], chart, self.update_table_bg_color)
        
        # Цвета таблицы (текст)
        row8 = ttk.Frame(scrollable_frame)
        row8.pack(fill=tk.X, pady=5)
        ttk.Label(row8, text="Table Text Colors:", font=("Arial", 10, "bold")).pack()
        row8_table_text = ttk.Frame(scrollable_frame)
        row8_table_text.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row8_table_text, "Text Red:", 'table_text_red', 0.0, 1.0, 
                                    default_values['table_text_red'], chart, self.update_table_text_color)
        self.create_slider_with_value(row8_table_text, "Text Green:", 'table_text_green', 0.0, 1.0, 
                                    default_values['table_text_green'], chart, self.update_table_text_color)
        self.create_slider_with_value(row8_table_text, "Text Blue:", 'table_text_blue', 0.0, 1.0, 
                                    default_values['table_text_blue'], chart, self.update_table_text_color)
        
        # Быстрый ввод HEX-кодов для таблицы
        row9 = ttk.Frame(scrollable_frame)
        row9.pack(fill=tk.X, pady=10)
        ttk.Label(row9, text="Quick HEX Input (Table Colors):", font=("Arial", 11, "bold")).pack()
        
        # Фон таблицы (HEX)
        row9_bg = ttk.Frame(scrollable_frame)
        row9_bg.pack(fill=tk.X, pady=5)
        ttk.Label(row9_bg, text="Background HEX:", width=20).pack(side=tk.LEFT, padx=5)
        table_bg_hex_entry = ttk.Entry(row9_bg, width=15)
        table_bg_hex_entry.pack(side=tk.LEFT, padx=5)
        table_bg_hex_entry.insert(0, "#000000")
        ttk.Button(row9_bg, text="Apply", 
                  command=lambda: self.apply_table_bg_hex(chart, table_bg_hex_entry.get())).pack(side=tk.LEFT, padx=5)
        
        # Текст таблицы (HEX)
        row9_text = ttk.Frame(scrollable_frame)
        row9_text.pack(fill=tk.X, pady=5)
        ttk.Label(row9_text, text="Text HEX:", width=20).pack(side=tk.LEFT, padx=5)
        table_text_hex_entry = ttk.Entry(row9_text, width=15)
        table_text_hex_entry.pack(side=tk.LEFT, padx=5)
        table_text_hex_entry.insert(0, "#ffffff")
        ttk.Button(row9_text, text="Apply", 
                  command=lambda: self.apply_table_text_hex(chart, table_text_hex_entry.get())).pack(side=tk.LEFT, padx=5)
        
        # Цвет выделенной строки (HEX)
        row9_selected = ttk.Frame(scrollable_frame)
        row9_selected.pack(fill=tk.X, pady=5)
        ttk.Label(row9_selected, text="Selected Row HEX:", width=20).pack(side=tk.LEFT, padx=5)
        table_selected_hex_entry = ttk.Entry(row9_selected, width=15)
        table_selected_hex_entry.pack(side=tk.LEFT, padx=5)
        table_selected_hex_entry.insert(0, "#0f0f0f")
        ttk.Button(row9_selected, text="Apply", 
                  command=lambda: self.apply_table_selected_hex(chart, table_selected_hex_entry.get())).pack(side=tk.LEFT, padx=5)
        
        # Пример популярных цветов
        row9_examples = ttk.Frame(scrollable_frame)
        row9_examples.pack(fill=tk.X, pady=5)
        ttk.Label(row9_examples, text="Quick presets:", font=("Arial", 9, "italic")).pack(anchor=tk.W, padx=5)
        presets_frame = ttk.Frame(scrollable_frame)
        presets_frame.pack(fill=tk.X, pady=2)
        
        preset_colors = [
            ("Black", "#000000"),
            ("Dark Gray", "#2b2b2b"),
            ("Navy", "#0a0e27"),
            ("Dark Green", "#001a00"),
            ("Purple", "#1a0033"),
            ("White", "#ffffff"),
            ("Light Gray", "#f0f0f0")
        ]
        
        for name, color in preset_colors:
            ttk.Button(presets_frame, text=name, 
                      command=lambda c=color, e=table_bg_hex_entry: self.set_hex_entry(e, c)).pack(side=tk.LEFT, padx=2)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
    
    def create_size_sliders(self, parent_frame, chart, default_values):
        """Создание ползунков размеров элементов"""
        canvas = tk.Canvas(parent_frame)
        scrollbar = ttk.Scrollbar(parent_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Основные размеры
        row1 = ttk.Frame(scrollable_frame)
        row1.pack(fill=tk.X, pady=5)
        ttk.Label(row1, text="Chart Sizes:", font=("Arial", 10, "bold")).pack()
        row1_sizes = ttk.Frame(scrollable_frame)
        row1_sizes.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row1_sizes, "Figure Width:", 'figure_width', 2.0, 12.0, 
                                    default_values['figure_width'], chart, self.update_figure_width)
        self.create_slider_with_value(row1_sizes, "Figure Height:", 'figure_height', 2.0, 8.0, 
                                    default_values['figure_height'], chart, self.update_figure_height)
        self.create_slider_with_value(row1_sizes, "Chart Area Width:", 'chart_area_width', 0.5, 1.0, 
                                    default_values['chart_area_width'], chart, self.update_chart_area_width)
        
        # Размеры элементов
        row2 = ttk.Frame(scrollable_frame)
        row2.pack(fill=tk.X, pady=5)
        ttk.Label(row2, text="Element Sizes:", font=("Arial", 10, "bold")).pack()
        row2_elements = ttk.Frame(scrollable_frame)
        row2_elements.pack(fill=tk.X, pady=2)
        # self.create_slider_with_value(row2_elements, "Legend Box Width:", 'legend_box_width', 0.1, 0.3, 
        #                             default_values['legend_box_width'], chart, self.update_legend_box_width)  # УДАЛЕНО
        self.create_slider_with_value(row2_elements, "Title Box Width:", 'title_box_width', 0.5, 1.0, 
                                    default_values['title_box_width'], chart, self.update_title_box_width)
        self.create_slider_with_value(row2_elements, "Marker Box Size:", 'marker_box_size', 0.01, 0.05, 
                                    default_values['marker_box_size'], chart, self.update_marker_box_size)
        
        # Размеры сетки
        row3 = ttk.Frame(scrollable_frame)
        row3.pack(fill=tk.X, pady=5)
        ttk.Label(row3, text="Grid Sizes:", font=("Arial", 10, "bold")).pack()
        row3_grid = ttk.Frame(scrollable_frame)
        row3_grid.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row3_grid, "Grid Cell Width:", 'grid_cell_width', 0.05, 0.2, 
                                    default_values['grid_cell_width'], chart, self.update_grid_cell_width)
        self.create_slider_with_value(row3_grid, "Grid Cell Height:", 'grid_cell_height', 0.05, 0.2, 
                                    default_values['grid_cell_height'], chart, self.update_grid_cell_height)
        self.create_slider_with_value(row3_grid, "Grid Major Width:", 'grid_major_width', 0.5, 1.0, 
                                    default_values['grid_major_width'], chart, self.update_grid_major_width)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
    
    def create_panel_sliders(self, parent_frame, chart, default_values):
        """Создание ползунков размеров панелей"""
        canvas = tk.Canvas(parent_frame)
        scrollbar = ttk.Scrollbar(parent_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Основные панели
        row1 = ttk.Frame(scrollable_frame)
        row1.pack(fill=tk.X, pady=5)
        ttk.Label(row1, text="Main Panels:", font=("Arial", 10, "bold")).pack()
        row1_panels = ttk.Frame(scrollable_frame)
        row1_panels.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row1_panels, "Side Panel Width:", 'side_panel_width', 0.1, 0.4, 
                                    default_values['side_panel_width'], chart, self.update_side_panel_width)
        self.create_slider_with_value(row1_panels, "Bottom Panel Height:", 'bottom_panel_height', 0.05, 0.3, 
                                    default_values['bottom_panel_height'], chart, self.update_bottom_panel_height)
        self.create_slider_with_value(row1_panels, "Top Panel Height:", 'top_panel_height', 0.05, 0.2, 
                                    default_values['top_panel_height'], chart, self.update_top_panel_height)
        
        # Торговые панели
        row2 = ttk.Frame(scrollable_frame)
        row2.pack(fill=tk.X, pady=5)
        ttk.Label(row2, text="Trading Panels:", font=("Arial", 10, "bold")).pack()
        row2_trading = ttk.Frame(scrollable_frame)
        row2_trading.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row2_trading, "Trading Panel Width:", 'trading_panel_width', 0.2, 0.4, 
                                    default_values['trading_panel_width'], chart, self.update_trading_panel_width)
        self.create_slider_with_value(row2_trading, "Portfolio Panel Width:", 'portfolio_panel_width', 0.25, 0.45, 
                                    default_values['portfolio_panel_width'], chart, self.update_portfolio_panel_width)
        self.create_slider_with_value(row2_trading, "Orderbook Panel Width:", 'orderbook_panel_width', 0.25, 0.5, 
                                    default_values['orderbook_panel_width'], chart, self.update_orderbook_panel_width)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
    
    def create_window_sliders(self, parent_frame, chart, default_values):
        """Создание ползунков размеров окон"""
        canvas = tk.Canvas(parent_frame)
        scrollbar = ttk.Scrollbar(parent_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Основные окна
        row1 = ttk.Frame(scrollable_frame)
        row1.pack(fill=tk.X, pady=5)
        ttk.Label(row1, text="Main Windows:", font=("Arial", 10, "bold")).pack()
        row1_windows = ttk.Frame(scrollable_frame)
        row1_windows.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row1_windows, "Main Window Width:", 'main_window_width', 0.5, 1.0, 
                                    default_values['main_window_width'], chart, self.update_main_window_width)
        self.create_slider_with_value(row1_windows, "Chart Window Width:", 'chart_window_width', 0.5, 1.0, 
                                    default_values['chart_window_width'], chart, self.update_chart_window_width)
        self.create_slider_with_value(row1_windows, "Control Panel Width:", 'control_panel_width', 0.15, 0.4, 
                                    default_values['control_panel_width'], chart, self.update_control_panel_width)
        
        # Диалоговые окна
        row2 = ttk.Frame(scrollable_frame)
        row2.pack(fill=tk.X, pady=5)
        ttk.Label(row2, text="Dialog Windows:", font=("Arial", 10, "bold")).pack()
        row2_dialogs = ttk.Frame(scrollable_frame)
        row2_dialogs.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row2_dialogs, "Dialog Width:", 'dialog_width', 0.2, 0.6, 
                                    default_values['dialog_width'], chart, self.update_dialog_width)
        self.create_slider_with_value(row2_dialogs, "Modal Width:", 'modal_width', 0.3, 0.7, 
                                    default_values['modal_width'], chart, self.update_modal_width)
        self.create_slider_with_value(row2_dialogs, "Popup Width:", 'popup_width', 0.2, 0.5, 
                                    default_values['popup_width'], chart, self.update_popup_width)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
    
    def create_message_sliders(self, parent_frame, chart, default_values):
        """Создание ползунков размеров сообщений"""
        canvas = tk.Canvas(parent_frame)
        scrollbar = ttk.Scrollbar(parent_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Уведомления
        row1 = ttk.Frame(scrollable_frame)
        row1.pack(fill=tk.X, pady=5)
        ttk.Label(row1, text="Notifications:", font=("Arial", 10, "bold")).pack()
        row1_notifications = ttk.Frame(scrollable_frame)
        row1_notifications.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row1_notifications, "Notification Width:", 'notification_width', 0.2, 0.4, 
                                    default_values['notification_width'], chart, self.update_notification_width)
        self.create_slider_with_value(row1_notifications, "Tooltip Width:", 'tooltip_width', 0.1, 0.3, 
                                    default_values['tooltip_width'], chart, self.update_tooltip_width)
        self.create_slider_with_value(row1_notifications, "Success Message Width:", 'success_message_width', 0.2, 0.4, 
                                    default_values['success_message_width'], chart, self.update_success_message_width)
        
        # Сообщения об ошибках
        row2 = ttk.Frame(scrollable_frame)
        row2.pack(fill=tk.X, pady=5)
        ttk.Label(row2, text="Error Messages:", font=("Arial", 10, "bold")).pack()
        row2_errors = ttk.Frame(scrollable_frame)
        row2_errors.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row2_errors, "Error Message Width:", 'error_message_width', 0.25, 0.5, 
                                    default_values['error_message_width'], chart, self.update_error_message_width)
        self.create_slider_with_value(row2_errors, "Warning Message Width:", 'warning_message_width', 0.25, 0.45, 
                                    default_values['warning_message_width'], chart, self.update_warning_message_width)
        self.create_slider_with_value(row2_errors, "Info Message Width:", 'info_message_width', 0.15, 0.35, 
                                    default_values['info_message_width'], chart, self.update_info_message_width)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
    
    def create_trading_sliders(self, parent_frame, chart, default_values):
        """Создание ползунков размеров торговых элементов"""
        canvas = tk.Canvas(parent_frame)
        scrollbar = ttk.Scrollbar(parent_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Торговые элементы
        row1 = ttk.Frame(scrollable_frame)
        row1.pack(fill=tk.X, pady=5)
        ttk.Label(row1, text="Trading Elements:", font=("Arial", 10, "bold")).pack()
        row1_trading = ttk.Frame(scrollable_frame)
        row1_trading.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row1_trading, "Spread Box Width:", 'spread_box_width', 0.08, 0.2, 
                                    default_values['spread_box_width'], chart, self.update_spread_box_width)
        self.create_slider_with_value(row1_trading, "Price Label Width:", 'price_label_width', 0.05, 0.15, 
                                    default_values['price_label_width'], chart, self.update_price_label_width)
        self.create_slider_with_value(row1_trading, "Volume Bar Width:", 'volume_bar_width', 0.5, 1.0, 
                                    default_values['volume_bar_width'], chart, self.update_volume_bar_width)
        
        # Аналитические элементы
        row2 = ttk.Frame(scrollable_frame)
        row2.pack(fill=tk.X, pady=5)
        ttk.Label(row2, text="Analysis Elements:", font=("Arial", 10, "bold")).pack()
        row2_analysis = ttk.Frame(scrollable_frame)
        row2_analysis.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row2_analysis, "Trend Line Box Width:", 'trend_line_box_width', 0.05, 0.2, 
                                    default_values['trend_line_box_width'], chart, self.update_trend_line_box_width)
        self.create_slider_with_value(row2_analysis, "Badge Width:", 'badge_width', 0.03, 0.1, 
                                    default_values['badge_width'], chart, self.update_badge_width)
        self.create_slider_with_value(row2_analysis, "Progress Bar Width:", 'progress_bar_width', 0.1, 0.4, 
                                    default_values['progress_bar_width'], chart, self.update_progress_bar_width)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
    
    def create_system_sliders(self, parent_frame, chart, default_values):
        """Создание ползунков размеров системных элементов"""
        canvas = tk.Canvas(parent_frame)
        scrollbar = ttk.Scrollbar(parent_frame, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)
        
        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )
        
        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        
        # Системные элементы
        row1 = ttk.Frame(scrollable_frame)
        row1.pack(fill=tk.X, pady=5)
        ttk.Label(row1, text="System Elements:", font=("Arial", 10, "bold")).pack()
        row1_system = ttk.Frame(scrollable_frame)
        row1_system.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row1_system, "Menu Bar Width:", 'menu_bar_width', 0.5, 1.0, 
                                    default_values['menu_bar_width'], chart, self.update_menu_bar_width)
        self.create_slider_with_value(row1_system, "Toolbar Width:", 'toolbar_width', 0.4, 0.8, 
                                    default_values['toolbar_width'], chart, self.update_toolbar_width)
        self.create_slider_with_value(row1_system, "Status Bar Width:", 'status_bar_width', 0.5, 1.0, 
                                    default_values['status_bar_width'], chart, self.update_status_bar_width)
        
        # Кнопки управления
        row2 = ttk.Frame(scrollable_frame)
        row2.pack(fill=tk.X, pady=5)
        ttk.Label(row2, text="Control Buttons:", font=("Arial", 10, "bold")).pack()
        row2_buttons = ttk.Frame(scrollable_frame)
        row2_buttons.pack(fill=tk.X, pady=2)
        self.create_slider_with_value(row2_buttons, "Close Button Width:", 'close_button_width', 0.01, 0.05, 
                                    default_values['close_button_width'], chart, self.update_close_button_width)
        self.create_slider_with_value(row2_buttons, "Minimize Button Width:", 'minimize_button_width', 0.01, 0.05, 
                                    default_values['minimize_button_width'], chart, self.update_minimize_button_width)
        self.create_slider_with_value(row2_buttons, "Maximize Button Width:", 'maximize_button_width', 0.01, 0.05, 
                                    default_values['maximize_button_width'], chart, self.update_maximize_button_width)
        
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
    
    def create_slider_with_value(self, parent, label_text, var_name, min_val, max_val, default_val, chart, update_func):
        """Создание ползунка с отображением значения"""
        # Создаем фрейм для ползунка
        slider_frame = ttk.Frame(parent)
        slider_frame.pack(side=tk.LEFT, padx=(0, 15))
        
        # Метка названия
        ttk.Label(slider_frame, text=label_text, font=('Arial', 8, 'bold')).pack(anchor=tk.W)
        
        # Фрейм для ползунка и значения
        control_frame = ttk.Frame(slider_frame)
        control_frame.pack(fill=tk.X)
        
        # Ползунок
        chart.slider_vars[var_name] = tk.DoubleVar(value=default_val)
        scale = ttk.Scale(control_frame, from_=min_val, to=max_val, variable=chart.slider_vars[var_name], 
                         orient=tk.HORIZONTAL, length=80, command=lambda v: self.update_slider_value(chart, var_name, update_func))
        scale.pack(side=tk.LEFT, padx=(0, 5))
        
        # Метка значения
        chart.slider_labels[var_name] = ttk.Label(control_frame, text=f"{default_val:.2f}", 
                                                 font=('Arial', 8), width=6)
        chart.slider_labels[var_name].pack(side=tk.LEFT)
    
    def update_slider_value(self, chart, var_name, update_func):
        """Обновление значения ползунка и вызов функции обновления"""
        value = chart.slider_vars[var_name].get()
        chart.slider_labels[var_name].config(text=f"{value:.2f}")
        update_func(chart)
        # Автосохранение настроек при изменении
        self.auto_save_settings(chart)
    
    def update_line_opacity(self, chart):
        """Обновление прозрачности линий"""
        opacity = chart.slider_vars['line_opacity'].get()
        chart.line_mexc.set_alpha(opacity)
        chart.line_binance.set_alpha(opacity)
        chart.line_bybit.set_alpha(opacity)
        chart.line_okx.set_alpha(opacity)
        chart.line_bitget.set_alpha(opacity)
        chart.line_dex.set_alpha(opacity)
        chart.fig.canvas.draw()
    
    def update_line_width(self, chart):
        """Обновление толщины линий"""
        width = chart.slider_vars['line_width'].get()
        chart.line_mexc.set_linewidth(width)
        chart.line_binance.set_linewidth(width)
        chart.line_bybit.set_linewidth(width)
        chart.line_okx.set_linewidth(width)
        chart.line_bitget.set_linewidth(width)
        chart.line_dex.set_linewidth(width)
        chart.fig.canvas.draw()
    
    def toggle_fill_between(self, chart, enabled):
        """Переключение fill_between"""
        chart.fill_enabled = enabled
        logger.info(f"Fill between {'enabled' if enabled else 'disabled'} for chart")
        # График обновится автоматически на следующем кадре анимации
        # Автосохранение настроек
        self.auto_save_settings(chart)
    
    def update_marker_size(self, chart):
        """Обновление размера маркера (отключено)"""
        pass
    
    def update_fill_opacity(self, chart):
        """Обновление прозрачности заливки (отключено)"""
        # Заливка отключена для лучшей производительности
        pass
    
    def update_font_size(self, chart):
        """Обновление размера шрифта"""
        size = int(chart.slider_vars['font_size'].get())
        chart.ax.tick_params(labelsize=size)
        chart.spread_text.set_fontsize(size + 4)
        chart.cex_price_label.set_fontsize(size)
        chart.binance_price_label.set_fontsize(size)
        chart.bybit_price_label.set_fontsize(size)
        chart.okx_price_label.set_fontsize(size)
        chart.dex_price_label.set_fontsize(size)
        chart.fig.canvas.draw()
    
    def update_grid_alpha(self, chart):
        """Обновление яркости сетки"""
        alpha = chart.slider_vars['grid_alpha'].get()
        chart.ax.grid(True, alpha=alpha, linestyle='-', linewidth=0.5)
        chart.fig.canvas.draw()
    
    def update_animation_speed(self, chart):
        """Обновление скорости анимации"""
        speed = int(chart.slider_vars['animation_speed'].get())
        if hasattr(chart, 'ani'):
            chart.ani.event_source.interval = speed
        chart.animation_interval = speed
    
    def update_y_margin(self, chart):
        """Обновление отступов по Y"""
        margin = chart.slider_vars['y_margin'].get()
        chart.y_margin = margin
        # Применяем только если не ручное масштабирование
        if not chart.manual_zoom:
            if len(chart.mexc_prices) > 0:
                all_prices = chart.mexc_prices.copy()
                if len(chart.dex_prices) > 0:
                    all_prices.extend(chart.dex_prices)
                min_price = min(all_prices)
                max_price = max(all_prices)
                price_range = max_price - min_price
                if price_range > 0:
                    margin_value = price_range * margin
                    chart.ax.set_ylim(min_price - margin_value, max_price + margin_value)
        chart.fig.canvas.draw()
    
    def update_spread_brightness(self, chart):
        """Обновление яркости отображения спреда"""
        brightness = chart.slider_vars['spread_brightness'].get()
        chart.spread_brightness = brightness
        # Обновляем цвета спреда с учетом яркости
        if hasattr(chart, 'current_spread'):
            spread = chart.current_spread
            if abs(spread) >= 5.0:
                color = f'#{int(255/brightness):02x}4444'
            elif abs(spread) >= 2.0:
                color = f'#{int(255/brightness):02x}aa44'
            else:
                color = f'44{int(255/brightness):02x}44'
            chart.spread_text.set_color(color)
        chart.fig.canvas.draw()
    
    def update_title_size(self, chart):
        """Обновление размера заголовка"""
        size = int(chart.slider_vars['title_size'].get())
        chart.ax.set_title(chart.ax.get_title(), fontsize=size, fontweight='bold')
        chart.fig.canvas.draw()
    
    def update_legend_size(self, chart):
        """Обновление размера легенды - УДАЛЕНО"""
        # size = int(chart.slider_vars['legend_size'].get())
        # legend = chart.ax.get_legend()
        # if legend:
        #     for text in legend.get_texts():
        #         text.set_fontsize(size)
        # chart.fig.canvas.draw()
        pass
    
    def update_axis_label_size(self, chart):
        """Обновление размера подписей осей"""
        size = int(chart.slider_vars['axis_label_size'].get())
        chart.ax.set_xlabel(chart.ax.get_xlabel(), fontsize=size)
        chart.ax.set_ylabel(chart.ax.get_ylabel(), fontsize=size)
        chart.fig.canvas.draw()
    
    def update_tick_size(self, chart):
        """Обновление размера делений"""
        size = int(chart.slider_vars['tick_size'].get())
        chart.ax.tick_params(labelsize=size)
        chart.fig.canvas.draw()
    
    def update_x_margin(self, chart):
        """Обновление отступов по X"""
        margin = chart.slider_vars['x_margin'].get()
        chart.x_margin = margin
        if not chart.manual_zoom and len(chart.times) > 0:
            times_np = np.array(chart.times)
            if len(times_np) > 1:
                time_range = times_np[-1] - times_np[0]
                margin_value = time_range * margin
                chart.ax.set_xlim(times_np[0] - margin_value, times_np[-1] + margin_value)
        chart.fig.canvas.draw()
    
    def update_line_style_alpha(self, chart):
        """Обновление прозрачности стиля линий"""
        alpha = chart.slider_vars['line_style_alpha'].get()
        chart.line_mexc.set_alpha(alpha)
        chart.line_dex.set_alpha(alpha)
        chart.fig.canvas.draw()
    
    def update_background_alpha(self, chart):
        """Обновление прозрачности фона"""
        alpha = chart.slider_vars['background_alpha'].get()
        chart.ax.set_facecolor(f'#000000{int(alpha*255):02x}')
        chart.fig.canvas.draw()
    
    def update_border_width(self, chart):
        """Обновление толщины границ"""
        width = chart.slider_vars['border_width'].get()
        for spine in chart.ax.spines.values():
            spine.set_linewidth(width)
        chart.fig.canvas.draw()
    
    def update_data_point_size(self, chart):
        """Обновление размера точек данных (отключено)"""
        pass
    
    def update_trend_line_width(self, chart):
        """Обновление толщины трендовых линий"""
        width = chart.slider_vars['trend_line_width'].get()
        chart.cex_guide.set_linewidth(width)
        chart.binance_guide.set_linewidth(width)
        chart.bybit_guide.set_linewidth(width)
        chart.okx_guide.set_linewidth(width)
        chart.dex_guide.set_linewidth(width)
        chart.fig.canvas.draw()
    
    def update_volume_alpha(self, chart):
        """Обновление прозрачности объема (отключено)"""
        # Заливка отключена для лучшей производительности
        pass
    
    def update_cex_color(self, chart):
        """Обновление цвета CEX линии"""
        r = chart.slider_vars['cex_color_red'].get()
        g = chart.slider_vars['cex_color_green'].get()
        b = chart.slider_vars['cex_color_blue'].get()
        color = (r, g, b)
        chart.line_mexc.set_color(color)
        chart.cex_guide.set_color(color)
        chart.cex_marker.set_color(color)
        chart.cex_price_label.set_color(color)
        chart.cex_badge.set_color(color)
        chart.fig.canvas.draw()
    
    def update_dex_color(self, chart):
        """Обновление цвета DEX линии"""
        r = chart.slider_vars['dex_color_red'].get()
        g = chart.slider_vars['dex_color_green'].get()
        b = chart.slider_vars['dex_color_blue'].get()
        color = (r, g, b)
        chart.line_dex.set_color(color)
        chart.dex_guide.set_color(color)
        chart.dex_marker.set_color(color)
        chart.dex_price_label.set_color(color)
        chart.dex_badge.set_color(color)
        chart.fig.canvas.draw()
    
    def update_grid_line_width(self, chart):
        """Обновление толщины линий сетки"""
        width = chart.slider_vars['grid_line_width'].get()
        chart.ax.grid(True, linewidth=width)
        chart.fig.canvas.draw()
    
    def update_grid_line_style(self, chart):
        """Обновление стиля линий сетки"""
        style_val = chart.slider_vars['grid_line_style'].get()
        styles = ['-', '--', '-.', ':', ' ']
        style = styles[int(style_val) % len(styles)]
        chart.ax.grid(True, linestyle=style)
        chart.fig.canvas.draw()
    
    def update_spine_color(self, chart):
        """Обновление цвета границ"""
        r = chart.slider_vars['spine_color_red'].get()
        g = chart.slider_vars['spine_color_green'].get()
        b = chart.slider_vars['spine_color_blue'].get()
        color = (r, g, b)
        for spine in chart.ax.spines.values():
            spine.set_color(color)
        chart.fig.canvas.draw()
    
    def update_text_color(self, chart):
        """Обновление цвета текста"""
        r = chart.slider_vars['text_color_red'].get()
        g = chart.slider_vars['text_color_green'].get()
        b = chart.slider_vars['text_color_blue'].get()
        color = (r, g, b)
        chart.ax.tick_params(colors=color)
        chart.ax.set_xlabel(chart.ax.get_xlabel(), color=color)
        chart.ax.set_ylabel(chart.ax.get_ylabel(), color=color)
        chart.fig.canvas.draw()
    
    def update_marker_edge_width(self, chart):
        """Обновление толщины границы маркера (отключено)"""
        pass
    
    def update_marker_alpha(self, chart):
        """Обновление прозрачности маркера (отключено)"""
        pass
    
    def update_fill_color(self, chart):
        """Обновление цвета заливки (отключено)"""
        # Заливка отключена для лучшей производительности
        pass
    
    def update_title_color(self, chart):
        """Обновление цвета заголовка"""
        r = chart.slider_vars['title_color_red'].get()
        g = chart.slider_vars['title_color_green'].get()
        b = chart.slider_vars['title_color_blue'].get()
        color = (r, g, b)
        chart.ax.set_title(chart.ax.get_title(), color=color)
        chart.fig.canvas.draw()
    
    def update_table_bg_color(self, chart):
        """Обновление цвета фона таблицы"""
        r = chart.slider_vars['table_bg_red'].get()
        g = chart.slider_vars['table_bg_green'].get()
        b = chart.slider_vars['table_bg_blue'].get()
        # Конвертируем из 0-1 в hex
        bg_color = f'#{int(r*255):02x}{int(g*255):02x}{int(b*255):02x}'
        
        # Применяем к стилю таблицы
        style = ttk.Style(self.root)
        style.configure('Treeview', background=bg_color, fieldbackground=bg_color)
        style.configure('Treeview.Heading', background=bg_color)
        logger.info(f"Table background color updated to {bg_color}")
    
    def update_table_text_color(self, chart):
        """Обновление цвета текста таблицы"""
        r = chart.slider_vars['table_text_red'].get()
        g = chart.slider_vars['table_text_green'].get()
        b = chart.slider_vars['table_text_blue'].get()
        # Конвертируем из 0-1 в hex
        text_color = f'#{int(r*255):02x}{int(g*255):02x}{int(b*255):02x}'
        
        # Применяем к стилю таблицы
        style = ttk.Style(self.root)
        style.configure('Treeview', foreground=text_color)
        style.configure('Treeview.Heading', foreground=text_color)
        logger.info(f"Table text color updated to {text_color}")
    
    def apply_table_bg_hex(self, chart, hex_color):
        """Применение HEX-цвета к фону таблицы"""
        try:
            # Проверяем валидность hex-кода
            hex_color = hex_color.strip()
            if not hex_color.startswith('#'):
                hex_color = '#' + hex_color
            
            # Пробуем применить цвет
            style = ttk.Style(self.root)
            style.configure('Treeview', background=hex_color, fieldbackground=hex_color)
            style.configure('Treeview.Heading', background=hex_color)
            
            # Обновляем RGB ползунки чтобы они соответствовали
            r = int(hex_color[1:3], 16) / 255.0
            g = int(hex_color[3:5], 16) / 255.0
            b = int(hex_color[5:7], 16) / 255.0
            
            if 'table_bg_red' in chart.slider_vars:
                chart.slider_vars['table_bg_red'].set(r)
                chart.slider_labels['table_bg_red'].config(text=f"{r:.2f}")
                chart.slider_vars['table_bg_green'].set(g)
                chart.slider_labels['table_bg_green'].config(text=f"{g:.2f}")
                chart.slider_vars['table_bg_blue'].set(b)
                chart.slider_labels['table_bg_blue'].config(text=f"{b:.2f}")
            
            logger.info(f"Table background color set to {hex_color}")
            messagebox.showinfo("Success", f"Background color set to {hex_color}")
        except Exception as e:
            logger.error(f"Invalid HEX color: {hex_color} - {e}")
            messagebox.showerror("Error", f"Invalid HEX color format!\nExample: #2b2b2b or 2b2b2b")
    
    def apply_table_text_hex(self, chart, hex_color):
        """Применение HEX-цвета к тексту таблицы"""
        try:
            # Проверяем валидность hex-кода
            hex_color = hex_color.strip()
            if not hex_color.startswith('#'):
                hex_color = '#' + hex_color
            
            # Пробуем применить цвет
            style = ttk.Style(self.root)
            style.configure('Treeview', foreground=hex_color)
            style.configure('Treeview.Heading', foreground=hex_color)
            
            # Обновляем RGB ползунки
            r = int(hex_color[1:3], 16) / 255.0
            g = int(hex_color[3:5], 16) / 255.0
            b = int(hex_color[5:7], 16) / 255.0
            
            if 'table_text_red' in chart.slider_vars:
                chart.slider_vars['table_text_red'].set(r)
                chart.slider_labels['table_text_red'].config(text=f"{r:.2f}")
                chart.slider_vars['table_text_green'].set(g)
                chart.slider_labels['table_text_green'].config(text=f"{g:.2f}")
                chart.slider_vars['table_text_blue'].set(b)
                chart.slider_labels['table_text_blue'].config(text=f"{b:.2f}")
            
            logger.info(f"Table text color set to {hex_color}")
            messagebox.showinfo("Success", f"Text color set to {hex_color}")
        except Exception as e:
            logger.error(f"Invalid HEX color: {hex_color} - {e}")
            messagebox.showerror("Error", f"Invalid HEX color format!\nExample: #ffffff or ffffff")
    
    def apply_table_selected_hex(self, chart, hex_color):
        """Применение HEX-цвета к выделенной строке таблицы"""
        try:
            # Проверяем валидность hex-кода
            hex_color = hex_color.strip()
            if not hex_color.startswith('#'):
                hex_color = '#' + hex_color
            
            # Пробуем применить цвет
            style = ttk.Style(self.root)
            style.map('Treeview', background=[('selected', hex_color)])
            
            logger.info(f"Table selected row color set to {hex_color}")
            messagebox.showinfo("Success", f"Selected row color set to {hex_color}")
        except Exception as e:
            logger.error(f"Invalid HEX color: {hex_color} - {e}")
            messagebox.showerror("Error", f"Invalid HEX color format!\nExample: #0f0f0f or 0f0f0f")
    
    def set_hex_entry(self, entry_widget, hex_color):
        """Вставляет HEX-код в текстовое поле"""
        entry_widget.delete(0, tk.END)
        entry_widget.insert(0, hex_color)
    
    def update_legend_alpha(self, chart):
        """Обновление прозрачности легенды - УДАЛЕНО"""
        # alpha = chart.slider_vars['legend_alpha'].get()
        # legend = chart.ax.get_legend()
        # if legend:
        #     legend.get_frame().set_alpha(alpha)
        # chart.fig.canvas.draw()
        pass
    
    def update_legend_frame_width(self, chart):
        """Обновление толщины рамки легенды - УДАЛЕНО"""
        # width = chart.slider_vars['legend_frame_width'].get()
        # legend = chart.ax.get_legend()
        # if legend:
        #     legend.get_frame().set_linewidth(width)
        # chart.fig.canvas.draw()
        pass
    
    def update_axis_ticks_length(self, chart):
        """Обновление длины делений"""
        length = chart.slider_vars['axis_ticks_length'].get()
        chart.ax.tick_params(length=length)
        chart.fig.canvas.draw()
    
    def update_axis_ticks_width(self, chart):
        """Обновление толщины делений"""
        width = chart.slider_vars['axis_ticks_width'].get()
        chart.ax.tick_params(width=width)
        chart.fig.canvas.draw()
    
    def update_axis_ticks_direction(self, chart):
        """Обновление направления делений"""
        direction = chart.slider_vars['axis_ticks_direction'].get()
        directions = ['in', 'out', 'inout']
        direction_name = directions[int(direction) % len(directions)]
        chart.ax.tick_params(direction=direction_name)
        chart.fig.canvas.draw()
    
    def update_minor_ticks_alpha(self, chart):
        """Обновление прозрачности минорных делений"""
        alpha = chart.slider_vars['minor_ticks_alpha'].get()
        chart.ax.tick_params(which='minor', alpha=alpha)
        chart.fig.canvas.draw()
    
    def update_major_ticks_alpha(self, chart):
        """Обновление прозрачности мажорных делений"""
        alpha = chart.slider_vars['major_ticks_alpha'].get()
        chart.ax.tick_params(which='major', alpha=alpha)
        chart.fig.canvas.draw()
    
    def update_tick_label_pad(self, chart):
        """Обновление отступа подписей делений"""
        pad = chart.slider_vars['tick_label_pad'].get()
        chart.ax.tick_params(pad=pad)
        chart.fig.canvas.draw()
    
    def update_axis_label_pad(self, chart):
        """Обновление отступа подписей осей"""
        pad = chart.slider_vars['axis_label_pad'].get()
        chart.ax.set_xlabel(chart.ax.get_xlabel(), labelpad=pad)
        chart.ax.set_ylabel(chart.ax.get_ylabel(), labelpad=pad)
        chart.fig.canvas.draw()
    
    def update_title_pad(self, chart):
        """Обновление отступа заголовка"""
        pad = chart.slider_vars['title_pad'].get()
        chart.ax.set_title(chart.ax.get_title(), pad=pad)
        chart.fig.canvas.draw()
    
    # === ФУНКЦИИ ОБНОВЛЕНИЯ РАЗМЕРОВ ===
    
    def update_figure_width(self, chart):
        """Обновление ширины фигуры"""
        width = chart.slider_vars['figure_width'].get()
        chart.fig.set_figwidth(width)
        chart.fig.canvas.draw()
    
    def update_figure_height(self, chart):
        """Обновление высоты фигуры"""
        height = chart.slider_vars['figure_height'].get()
        chart.fig.set_figheight(height)
        chart.fig.canvas.draw()
    
    def update_chart_area_width(self, chart):
        """Обновление ширины области графика"""
        width = chart.slider_vars['chart_area_width'].get()
        chart.ax.set_position([0.1, 0.1, width, 0.8])
        chart.fig.canvas.draw()
    
    def update_legend_box_width(self, chart):
        """Обновление ширины блока легенды - УДАЛЕНО"""
        # width = chart.slider_vars['legend_box_width'].get()
        # legend = chart.ax.get_legend()
        # if legend:
        #     legend.get_frame().set_boxstyle(f"round,pad={width}")
        # chart.fig.canvas.draw()
        pass
    
    def update_title_box_width(self, chart):
        """Обновление ширины блока заголовка"""
        width = chart.slider_vars['title_box_width'].get()
        chart.ax.set_title(chart.ax.get_title(), bbox={'boxstyle': f"round,pad={width}"})
        chart.fig.canvas.draw()
    
    def update_marker_box_size(self, chart):
        """Обновление размера блока маркера (отключено)"""
        pass
    
    def update_grid_cell_width(self, chart):
        """Обновление ширины ячейки сетки"""
        width = chart.slider_vars['grid_cell_width'].get()
        chart.ax.grid(True, linewidth=width * 10)
        chart.fig.canvas.draw()
    
    def update_grid_cell_height(self, chart):
        """Обновление высоты ячейки сетки"""
        height = chart.slider_vars['grid_cell_height'].get()
        chart.ax.grid(True, linewidth=height * 10)
        chart.fig.canvas.draw()
    
    def update_grid_major_width(self, chart):
        """Обновление ширины мажорной сетки"""
        width = chart.slider_vars['grid_major_width'].get()
        chart.ax.grid(True, linewidth=width * 2)
        chart.fig.canvas.draw()
    
    def update_side_panel_width(self, chart):
        """Обновление ширины боковой панели"""
        width = chart.slider_vars['side_panel_width'].get()
        # Применяем к позиции графика
        chart.ax.set_position([width, 0.1, 0.8-width, 0.8])
        chart.fig.canvas.draw()
    
    def update_bottom_panel_height(self, chart):
        """Обновление высоты нижней панели"""
        height = chart.slider_vars['bottom_panel_height'].get()
        chart.ax.set_position([0.1, height, 0.8, 0.8-height])
        chart.fig.canvas.draw()
    
    def update_top_panel_height(self, chart):
        """Обновление высоты верхней панели"""
        height = chart.slider_vars['top_panel_height'].get()
        chart.ax.set_position([0.1, 0.1, 0.8, 0.8-height])
        chart.fig.canvas.draw()
    
    def update_trading_panel_width(self, chart):
        """Обновление ширины торговой панели"""
        width = chart.slider_vars['trading_panel_width'].get()
        # Применяем к позиции графика
        chart.ax.set_position([0.1, 0.1, 0.8-width, 0.8])
        chart.fig.canvas.draw()
    
    def update_portfolio_panel_width(self, chart):
        """Обновление ширины панели портфеля"""
        width = chart.slider_vars['portfolio_panel_width'].get()
        chart.ax.set_position([0.1, 0.1, 0.8-width, 0.8])
        chart.fig.canvas.draw()
    
    def update_orderbook_panel_width(self, chart):
        """Обновление ширины панели ордербука"""
        width = chart.slider_vars['orderbook_panel_width'].get()
        chart.ax.set_position([0.1, 0.1, 0.8-width, 0.8])
        chart.fig.canvas.draw()
    
    def update_main_window_width(self, chart):
        """Обновление ширины главного окна"""
        width = chart.slider_vars['main_window_width'].get()
        chart.fig.set_figwidth(width * 10)
        chart.fig.canvas.draw()
    
    def update_chart_window_width(self, chart):
        """Обновление ширины окна графика"""
        width = chart.slider_vars['chart_window_width'].get()
        chart.fig.set_figwidth(width * 8)
        chart.fig.canvas.draw()
    
    def update_control_panel_width(self, chart):
        """Обновление ширины панели управления"""
        width = chart.slider_vars['control_panel_width'].get()
        chart.ax.set_position([width, 0.1, 0.8-width, 0.8])
        chart.fig.canvas.draw()
    
    def update_dialog_width(self, chart):
        """Обновление ширины диалогового окна"""
        width = chart.slider_vars['dialog_width'].get()
        chart.fig.set_figwidth(width * 6)
        chart.fig.canvas.draw()
    
    def update_modal_width(self, chart):
        """Обновление ширины модального окна"""
        width = chart.slider_vars['modal_width'].get()
        chart.fig.set_figwidth(width * 8)
        chart.fig.canvas.draw()
    
    def update_popup_width(self, chart):
        """Обновление ширины всплывающего окна"""
        width = chart.slider_vars['popup_width'].get()
        chart.fig.set_figwidth(width * 4)
        chart.fig.canvas.draw()
    
    def update_notification_width(self, chart):
        """Обновление ширины уведомления"""
        width = chart.slider_vars['notification_width'].get()
        # Применяем к размеру текста
        chart.ax.text(0.5, 0.5, '', fontsize=width * 20, transform=chart.ax.transAxes)
        chart.fig.canvas.draw()
    
    def update_tooltip_width(self, chart):
        """Обновление ширины подсказки"""
        width = chart.slider_vars['tooltip_width'].get()
        chart.ax.text(0.5, 0.5, '', fontsize=width * 15, transform=chart.ax.transAxes)
        chart.fig.canvas.draw()
    
    def update_success_message_width(self, chart):
        """Обновление ширины сообщения об успехе"""
        width = chart.slider_vars['success_message_width'].get()
        chart.ax.text(0.5, 0.5, '', fontsize=width * 18, transform=chart.ax.transAxes)
        chart.fig.canvas.draw()
    
    def update_error_message_width(self, chart):
        """Обновление ширины сообщения об ошибке"""
        width = chart.slider_vars['error_message_width'].get()
        chart.ax.text(0.5, 0.5, '', fontsize=width * 22, transform=chart.ax.transAxes)
        chart.fig.canvas.draw()
    
    def update_warning_message_width(self, chart):
        """Обновление ширины предупреждения"""
        width = chart.slider_vars['warning_message_width'].get()
        chart.ax.text(0.5, 0.5, '', fontsize=width * 20, transform=chart.ax.transAxes)
        chart.fig.canvas.draw()
    
    def update_info_message_width(self, chart):
        """Обновление ширины информационного сообщения"""
        width = chart.slider_vars['info_message_width'].get()
        chart.ax.text(0.5, 0.5, '', fontsize=width * 16, transform=chart.ax.transAxes)
        chart.fig.canvas.draw()
    
    def update_spread_box_width(self, chart):
        """Обновление ширины блока спреда"""
        width = chart.slider_vars['spread_box_width'].get()
        # Применяем к размеру текста спреда
        if hasattr(chart, 'spread_text'):
            chart.spread_text.set_fontsize(width * 100)
        chart.fig.canvas.draw()
    
    def update_price_label_width(self, chart):
        """Обновление ширины метки цены"""
        width = chart.slider_vars['price_label_width'].get()
        chart.cex_price_label.set_fontsize(width * 80)
        chart.binance_price_label.set_fontsize(width * 80)
        chart.bybit_price_label.set_fontsize(width * 80)
        chart.okx_price_label.set_fontsize(width * 80)
        chart.dex_price_label.set_fontsize(width * 80)
        chart.fig.canvas.draw()
    
    def update_volume_bar_width(self, chart):
        """Обновление ширины бара объема"""
        width = chart.slider_vars['volume_bar_width'].get()
        if hasattr(chart, 'volume_bars'):
            for bar in chart.volume_bars:
                bar.set_width(width)
        chart.fig.canvas.draw()
    
    def update_trend_line_box_width(self, chart):
        """Обновление ширины блока трендовой линии"""
        width = chart.slider_vars['trend_line_box_width'].get()
        chart.cex_guide.set_linewidth(width * 5)
        chart.binance_guide.set_linewidth(width * 5)
        chart.dex_guide.set_linewidth(width * 5)
        chart.fig.canvas.draw()
    
    def update_badge_width(self, chart):
        """Обновление ширины бейджа"""
        width = chart.slider_vars['badge_width'].get()
        # Применяем к размеру шрифта бейджей
        if hasattr(chart, 'cex_badge'):
            chart.cex_badge.set_fontsize(width * 60)
        if hasattr(chart, 'binance_badge'):
            chart.binance_badge.set_fontsize(width * 60)
        if hasattr(chart, 'bybit_badge'):
            chart.bybit_badge.set_fontsize(width * 60)
        if hasattr(chart, 'okx_badge'):
            chart.okx_badge.set_fontsize(width * 60)
        if hasattr(chart, 'dex_badge'):
            chart.dex_badge.set_fontsize(width * 60)
        chart.fig.canvas.draw()
    
    def update_progress_bar_width(self, chart):
        """Обновление ширины прогресс-бара"""
        width = chart.slider_vars['progress_bar_width'].get()
        if hasattr(chart, 'progress_bar'):
            chart.progress_bar.set_width(width)
        chart.fig.canvas.draw()
    
    def update_menu_bar_width(self, chart):
        """Обновление ширины строки меню"""
        width = chart.slider_vars['menu_bar_width'].get()
        # Применяем к размеру заголовка
        chart.ax.set_title(chart.ax.get_title(), fontsize=width * 20)
        chart.fig.canvas.draw()
    
    def update_toolbar_width(self, chart):
        """Обновление ширины панели инструментов"""
        width = chart.slider_vars['toolbar_width'].get()
        # Применяем к размеру легенды
        legend = chart.ax.get_legend()
        if legend:
            legend.get_frame().set_linewidth(width * 3)
        chart.fig.canvas.draw()
    
    def update_status_bar_width(self, chart):
        """Обновление ширины строки состояния"""
        width = chart.slider_vars['status_bar_width'].get()
        # Применяем к размеру подписей осей
        chart.ax.set_xlabel(chart.ax.get_xlabel(), fontsize=width * 15)
        chart.ax.set_ylabel(chart.ax.get_ylabel(), fontsize=width * 15)
        chart.fig.canvas.draw()
    
    def update_close_button_width(self, chart):
        """Обновление ширины кнопки закрытия (отключено)"""
        pass
    
    def update_minimize_button_width(self, chart):
        """Обновление ширины кнопки сворачивания"""
        width = chart.slider_vars['minimize_button_width'].get()
        # Применяем к размеру делений
        chart.ax.tick_params(length=width * 100)
        chart.fig.canvas.draw()
    
    def update_maximize_button_width(self, chart):
        """Обновление ширины кнопки разворачивания"""
        width = chart.slider_vars['maximize_button_width'].get()
        # Применяем к размеру границ
        for spine in chart.ax.spines.values():
            spine.set_linewidth(width * 50)
        chart.fig.canvas.draw()
    
    def save_slider_settings(self, chart):
        """Сохранение настроек ползунков в файл (с уведомлением)"""
        try:
            settings = {}
            for var_name, var in chart.slider_vars.items():
                settings[var_name] = var.get()
            
            # Сохраняем дополнительные настройки
            if hasattr(chart, 'fill_enabled'):
                settings['fill_enabled'] = chart.fill_enabled
            
            with open('chart_settings.json', 'w', encoding='utf-8') as f:
                json.dump(settings, f, indent=2, ensure_ascii=False)
            
            messagebox.showinfo("Success", "Chart settings saved to chart_settings.json")
            logger.info("Chart settings saved")
        except Exception as e:
            logger.error(f"Error saving chart settings: {e}")
            messagebox.showerror("Error", f"Failed to save settings: {str(e)}")
    
    def auto_save_settings(self, chart):
        """Автосохранение настроек с задержкой (debounce) без уведомлений"""
        # Отменяем предыдущий таймер, если он существует
        if self.auto_save_timer is not None:
            self.root.after_cancel(self.auto_save_timer)
        
        # Устанавливаем новый таймер на 500мс
        self.auto_save_timer = self.root.after(500, lambda: self._do_auto_save(chart))
    
    def _do_auto_save(self, chart):
        """Выполнение фактического сохранения настроек"""
        try:
            settings = {}
            for var_name, var in chart.slider_vars.items():
                settings[var_name] = var.get()
            
            # Сохраняем дополнительные настройки
            if hasattr(chart, 'fill_enabled'):
                settings['fill_enabled'] = chart.fill_enabled
            
            with open('chart_settings.json', 'w', encoding='utf-8') as f:
                json.dump(settings, f, indent=2, ensure_ascii=False)
            
            logger.debug("Chart settings auto-saved")
        except Exception as e:
            logger.error(f"Error auto-saving chart settings: {e}")
    
    def load_slider_settings(self, chart):
        """Загрузка настроек ползунков из файла"""
        try:
            if os.path.exists('chart_settings.json'):
                with open('chart_settings.json', 'r', encoding='utf-8') as f:
                    settings = json.load(f)
                
                for var_name, value in settings.items():
                    if var_name in chart.slider_vars:
                        chart.slider_vars[var_name].set(value)
                        chart.slider_labels[var_name].config(text=f"{value:.2f}")
                
                # Загружаем дополнительные настройки
                if 'fill_enabled' in settings and hasattr(chart, 'fill_enabled'):
                    chart.fill_enabled = settings['fill_enabled']
                    # Обновляем чекбокс, если он существует
                    if hasattr(chart, 'fill_enabled_var'):
                        chart.fill_enabled_var.set(chart.fill_enabled)
                    logger.info(f"Loaded fill_enabled: {chart.fill_enabled}")
                
                # Применяем все изменения
                self.update_line_opacity(chart)
                self.update_line_width(chart)
                self.update_marker_size(chart)
                self.update_fill_opacity(chart)
                self.update_font_size(chart)
                self.update_grid_alpha(chart)
                self.update_title_size(chart)
                # self.update_legend_size(chart)  # УДАЛЕНО
                self.update_y_margin(chart)
                self.update_x_margin(chart)
                self.update_axis_label_size(chart)
                self.update_tick_size(chart)
                self.update_animation_speed(chart)
                self.update_spread_brightness(chart)
                self.update_line_style_alpha(chart)
                self.update_background_alpha(chart)
                self.update_border_width(chart)
                self.update_data_point_size(chart)
                self.update_trend_line_width(chart)
                self.update_volume_alpha(chart)
                # Новые функции
                self.update_cex_color(chart)
                self.update_dex_color(chart)
                self.update_grid_line_width(chart)
                self.update_grid_line_style(chart)
                self.update_spine_color(chart)
                self.update_text_color(chart)
                self.update_marker_edge_width(chart)
                self.update_marker_alpha(chart)
                self.update_fill_color(chart)
                self.update_title_color(chart)
                self.update_table_bg_color(chart)
                self.update_table_text_color(chart)
                # self.update_legend_alpha(chart)  # УДАЛЕНО
                # self.update_legend_frame_width(chart)  # УДАЛЕНО
                self.update_axis_ticks_length(chart)
                self.update_axis_ticks_width(chart)
                self.update_axis_ticks_direction(chart)
                self.update_minor_ticks_alpha(chart)
                self.update_major_ticks_alpha(chart)
                self.update_tick_label_pad(chart)
                self.update_axis_label_pad(chart)
                self.update_title_pad(chart)
                # Функции размеров
                self.update_figure_width(chart)
                self.update_figure_height(chart)
                self.update_chart_area_width(chart)
                # self.update_legend_box_width(chart)  # УДАЛЕНО
                self.update_title_box_width(chart)
                self.update_marker_box_size(chart)
                self.update_grid_cell_width(chart)
                self.update_grid_cell_height(chart)
                self.update_grid_major_width(chart)
                self.update_side_panel_width(chart)
                self.update_bottom_panel_height(chart)
                self.update_top_panel_height(chart)
                self.update_trading_panel_width(chart)
                self.update_portfolio_panel_width(chart)
                self.update_orderbook_panel_width(chart)
                self.update_main_window_width(chart)
                self.update_chart_window_width(chart)
                self.update_control_panel_width(chart)
                self.update_dialog_width(chart)
                self.update_modal_width(chart)
                self.update_popup_width(chart)
                self.update_notification_width(chart)
                self.update_tooltip_width(chart)
                self.update_success_message_width(chart)
                self.update_error_message_width(chart)
                self.update_warning_message_width(chart)
                self.update_info_message_width(chart)
                self.update_spread_box_width(chart)
                self.update_price_label_width(chart)
                self.update_volume_bar_width(chart)
                self.update_trend_line_box_width(chart)
                self.update_badge_width(chart)
                self.update_progress_bar_width(chart)
                self.update_menu_bar_width(chart)
                self.update_toolbar_width(chart)
                self.update_status_bar_width(chart)
                self.update_close_button_width(chart)
                self.update_minimize_button_width(chart)
                self.update_maximize_button_width(chart)
                
                messagebox.showinfo("Success", "Chart settings loaded from chart_settings.json")
                logger.info("Chart settings loaded")
            else:
                messagebox.showwarning("Warning", "No settings file found")
        except Exception as e:
            logger.error(f"Error loading chart settings: {e}")
            messagebox.showerror("Error", f"Failed to load settings: {str(e)}")
    
    def reset_all_sliders(self, chart):
        """Сброс всех ползунков к значениям по умолчанию"""
        default_values = {
            'line_opacity': 0.9,
            'line_width': 1.28125,
            'marker_size': 8.0,
            'fill_opacity': 0.2,
            'font_size': 8.0,
            'grid_alpha': 0.2,
            'title_size': 16.0,
            'legend_size': 11.0,
            'y_margin': 0.5,
            'x_margin': 0.0,
            'axis_label_size': 12.0,
            'tick_size': 10.0,
            'animation_speed': 100.0,
            'spread_brightness': 1.0,
            'line_style_alpha': 0.8,
            'background_alpha': 0.1,
            'border_width': 1.0,
            'data_point_size': 6.0,
            'trend_line_width': 2.0,
            'volume_alpha': 0.3,
            # Цвета таблицы
            'table_bg_red': 0.0,
            'table_bg_green': 0.0,
            'table_bg_blue': 0.0,
            'table_text_red': 1.0,
            'table_text_green': 1.0,
            'table_text_blue': 1.0
        }
        
        for var_name, default_val in default_values.items():
            if var_name in chart.slider_vars:
                chart.slider_vars[var_name].set(default_val)
                chart.slider_labels[var_name].config(text=f"{default_val:.2f}")
        
        # Применяем все изменения
        self.update_line_opacity(chart)
        self.update_line_width(chart)
        self.update_marker_size(chart)
        self.update_fill_opacity(chart)
        self.update_font_size(chart)
        self.update_grid_alpha(chart)
        self.update_title_size(chart)
        # self.update_legend_size(chart)  # УДАЛЕНО
        self.update_y_margin(chart)
        self.update_x_margin(chart)
        self.update_axis_label_size(chart)
        self.update_tick_size(chart)
        self.update_animation_speed(chart)
        self.update_spread_brightness(chart)
        self.update_line_style_alpha(chart)
        self.update_background_alpha(chart)
        self.update_border_width(chart)
        self.update_data_point_size(chart)
        self.update_trend_line_width(chart)
        self.update_volume_alpha(chart)
        # Новые функции
        self.update_cex_color(chart)
        self.update_dex_color(chart)
        self.update_grid_line_width(chart)
        self.update_grid_line_style(chart)
        self.update_spine_color(chart)
        self.update_text_color(chart)
        self.update_marker_edge_width(chart)
        self.update_marker_alpha(chart)
        self.update_fill_color(chart)
        self.update_title_color(chart)
        self.update_table_bg_color(chart)
        self.update_table_text_color(chart)
        # self.update_legend_alpha(chart)  # УДАЛЕНО
        # self.update_legend_frame_width(chart)  # УДАЛЕНО
        self.update_axis_ticks_length(chart)
        self.update_axis_ticks_width(chart)
        self.update_axis_ticks_direction(chart)
        self.update_minor_ticks_alpha(chart)
        self.update_major_ticks_alpha(chart)
        self.update_tick_label_pad(chart)
        self.update_axis_label_pad(chart)
        self.update_title_pad(chart)
        # Функции размеров
        self.update_figure_width(chart)
        self.update_figure_height(chart)
        self.update_chart_area_width(chart)
        # self.update_legend_box_width(chart)  # УДАЛЕНО
        self.update_title_box_width(chart)
        self.update_marker_box_size(chart)
        self.update_grid_cell_width(chart)
        self.update_grid_cell_height(chart)
        self.update_grid_major_width(chart)
        self.update_side_panel_width(chart)
        self.update_bottom_panel_height(chart)
        self.update_top_panel_height(chart)
        self.update_trading_panel_width(chart)
        self.update_portfolio_panel_width(chart)
        self.update_orderbook_panel_width(chart)
        self.update_main_window_width(chart)
        self.update_chart_window_width(chart)
        self.update_control_panel_width(chart)
        self.update_dialog_width(chart)
        self.update_modal_width(chart)
        self.update_popup_width(chart)
        self.update_notification_width(chart)
        self.update_tooltip_width(chart)
        self.update_success_message_width(chart)
        self.update_error_message_width(chart)
        self.update_warning_message_width(chart)
        self.update_info_message_width(chart)
        self.update_spread_box_width(chart)
        self.update_price_label_width(chart)
        self.update_volume_bar_width(chart)
        self.update_trend_line_box_width(chart)
        self.update_badge_width(chart)
        self.update_progress_bar_width(chart)
        self.update_menu_bar_width(chart)
        self.update_toolbar_width(chart)
        self.update_status_bar_width(chart)
        self.update_close_button_width(chart)
        self.update_minimize_button_width(chart)
        self.update_maximize_button_width(chart)
    
    
    def run(self):
        """Запуск GUI"""
        self.root.mainloop()
    
    def on_closing(self):
        """Обработка закрытия окна"""
        logger.info("Closing application...")
        
        # Останавливаем фоновый мониторинг
        try:
            self.background_monitor.stop_monitoring()
            logger.info("Background monitoring stopped")
        except Exception as e:
            logger.error(f"Error stopping background monitoring: {e}")
        
        # Сохраняем черный список при закрытии
        try:
            self.background_monitor.save_blacklist()
            logger.info("Blacklist saved on exit")
        except Exception as e:
            logger.error(f"Error saving blacklist on exit: {e}")
        
        # Останавливаем все активные графики
        for chart, window in self.charts:
            try:
                logger.info(f"Stopping chart for {chart}")
                chart.stop()
                window.destroy()
            except Exception as e:
                logger.error(f"Error stopping chart: {e}")
        
        # Очищаем список графиков
        self.charts.clear()
        
        # Останавливаем все Spread History Charts
        for spread_chart in self.spread_charts:
            try:
                logger.info(f"Closing spread chart")
                spread_chart.close()
            except Exception as e:
                logger.error(f"Error closing spread chart: {e}")
        
        # Очищаем список spread charts
        self.spread_charts.clear()
        
        try:
            self.table_executor.shutdown(wait=False)
        except Exception as e:
            logger.error(f"Error shutting down table executor: {e}")
        
        # Закрываем главное окно
        self.root.destroy()
        
        # Принудительно завершаем все потоки
        try:
            import threading
            import os
            import sys
            
            # Ждем завершения всех потоков (максимум 2 секунды)
            for thread in threading.enumerate():
                if thread != threading.current_thread():
                    thread.join(timeout=2.0)
            
            logger.info("All threads stopped")
        except Exception as e:
            logger.error(f"Error stopping threads: {e}")
        
        # Принудительное завершение процесса
        try:
            logger.info("Force terminating application...")
            os._exit(0)
        except Exception as e:
            logger.error(f"Error force terminating: {e}")
            sys.exit(0)

        # Завершаем внешние графики PyQtGraph
        for symbol in list(self.chart_processes.keys()):
            try:
                self._cleanup_chart_process(symbol, terminate=True)
            except Exception as e:
                logger.error(f"Error closing external chart {symbol}: {e}")
        self.chart_processes.clear()

    def _open_external_chart_process(self, token):
        symbol = token.get('name')
        if not symbol:
            messagebox.showerror("Error", "Token has no name")
            return

        existing = self.chart_processes.get(symbol)
        if existing:
            proc = existing.get('proc')
            if proc and proc.poll() is None:
                messagebox.showinfo("Chart", f"Chart for {symbol} is already running")
                return
            self._cleanup_chart_process(symbol, terminate=False)

        worker_path = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'chart_worker.py'))
        if not os.path.exists(worker_path):
            messagebox.showerror("Error", f"chart_worker.py not found at {worker_path}")
            return

        try:
            # Передаем флаг --always-on-top если он включен
            cmd = [sys.executable, worker_path, symbol, "--stdin"]
            if self.charts_always_on_top:
                cmd.append("--always-on-top")
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
        except Exception as exc:
            logger.error("Failed to launch chart worker for %s: %s", symbol, exc)
            messagebox.showerror("Error", f"Failed to launch chart worker: {exc}")
            return

        self.chart_processes[symbol] = {
            "proc": proc,
            "stdin": proc.stdin,
            "path": worker_path,
            "history_sent": False,
        }
        self.chart_live_prices[symbol] = {}
        self._chart_stream_locks[symbol] = threading.Lock()
        self._start_direct_mexc_stream(symbol, token)
        if hasattr(self, 'status_label'):
            self.status_label.config(text=f"Launched PyQt chart for {symbol}")

        # Применяем флаг always-on-top к новому окну через небольшую задержку
        # (чтобы окно успело создаться)
        if self.charts_always_on_top:
            def apply_topmost_delayed():
                time.sleep(0.5)  # Ждем полсекунды, чтобы окно создалось
                self._apply_always_on_top_to_pyqt_charts(True)
            threading.Thread(target=apply_topmost_delayed, daemon=True).start()

        threading.Thread(
            target=self._send_history_and_prime_chart,
            args=(symbol,),
            daemon=True,
        ).start()

    def _send_history_and_prime_chart(self, token_name: str) -> None:
        try:
            self._send_chart_history(token_name)
        finally:
            try:
                self.root.after(0, lambda t=token_name: self.notify_chart_update(t))
            except Exception:
                pass

    def _start_direct_mexc_stream(self, token_name: str, token: dict) -> None:
        try:
            base_symbol = token.get('mexc') or token.get('name') or token_name
        except Exception:
            base_symbol = token_name

        symbol = str(base_symbol).upper()
        if symbol.endswith('_USDT'):
            ws_symbol = symbol
        elif symbol.endswith('USDT'):
            ws_symbol = symbol[:-4] + '_USDT'
        else:
            ws_symbol = f"{symbol}_USDT"

        existing = self.chart_direct_streams.get(token_name)
        if existing and existing.symbol == ws_symbol:
            return
        if existing:
            existing.stop()

        stream = DirectMexcStream(
            token_name=token_name,
            symbol=ws_symbol,
            forward_callback=self.forward_chart_tick,
            logger=logger,
        )
        self.chart_direct_streams[token_name] = stream
        stream.start()

    def _stop_direct_mexc_stream(self, token_name: str) -> None:
        stream = self.chart_direct_streams.pop(token_name, None)
        if stream:
            stream.stop()

    def _send_chart_history(self, token_name: str) -> None:
        info = self.chart_processes.get(token_name)
        if not info:
            return
        if info.get("history_sent"):
            return

        writer = info.get("stdin")
        proc = info.get("proc")
        if writer is None or proc is None:
            return

        if proc.poll() is not None:
            return

        history = None
        try:
            history = self.background_monitor.get_history(token_name)
        except Exception as exc:
            logger.error("Failed to get history for %s: %s", token_name, exc)
            return

        if not history:
            info["history_sent"] = True
            return

        try:
            times_deque = history.get('times')
        except AttributeError:
            times_deque = None

        if not times_deque:
            info["history_sent"] = True
            return

        times = list(times_deque)
        if not times:
            info["history_sent"] = True
            return

        limit = min(len(times), self._chart_history_limit)
        start_index = len(times) - limit

        last_prices: Optional[Dict[str, float]] = None

        lock = self._chart_stream_locks.setdefault(token_name, threading.Lock())
        pending_flush_failed = False

        rolling_prices: Dict[str, float] = {}

        with lock:
            history_has_dex = info.get("_history_contains_dex", False)
            for offset in range(limit):
                index = start_index + offset
                try:
                    ts_value = times[index]
                except IndexError:
                    break

                if proc.poll() is not None:
                    return

                try:
                    timestamp = float(ts_value)
                except (TypeError, ValueError):
                    continue

                prices: Dict[str, float] = {}
                for exchange in self._chart_exchange_order:
                    key = f"{exchange}_prices"
                    series = history.get(key)
                    if not series:
                        continue
                    try:
                        raw_value = series[index]
                    except (IndexError, TypeError):
                        try:
                            series_list = list(series)
                        except TypeError:
                            continue
                        if index >= len(series_list):
                            continue
                        raw_value = series_list[index]

                    if raw_value is None:
                        continue
                    try:
                        numeric = float(raw_value)
                    except (TypeError, ValueError):
                        continue
                    if math.isnan(numeric):
                        continue
                    prices[exchange] = numeric

                if not prices and not rolling_prices:
                    continue

                # Заполняем пропуски предыдущими значениями (step-like история)
                if rolling_prices:
                    for exch, val in rolling_prices.items():
                        prices.setdefault(exch, val)

                if not prices:
                    continue

                if 'dex' in rolling_prices and 'dex' not in prices:
                    prices['dex'] = rolling_prices['dex']

                if not history_has_dex and 'dex' in prices:
                    history_has_dex = True

                last_prices = prices.copy()

                for exch, val in prices.items():
                    rolling_prices[exch] = val

                payload = {
                    "token": token_name,
                    "timestamp": timestamp,
                    "prices": prices,
                }
                try:
                    writer.write(json.dumps(payload) + "\n")
                except Exception as exc:
                    logger.error("Failed to send history payload for %s: %s", token_name, exc)
                    return

            try:
                writer.flush()
            except Exception:
                pass

            if last_prices:
                self.chart_live_prices[token_name] = last_prices.copy()

            if history_has_dex:
                info["_history_contains_dex"] = True

            info["history_sent"] = True

            try:
                self._flush_pending_chart_payloads_locked(token_name, writer)
            except Exception:
                pending_flush_failed = True

        if pending_flush_failed:
            self._cleanup_chart_process(token_name, terminate=True)

    def _flush_pending_chart_payloads_locked(self, token_name: str, writer) -> None:
        info = self.chart_processes.get(token_name)
        if not info:
            return

        pending = info.get("pending_payloads")
        if not pending:
            return

        proc = info.get("proc")
        if proc is None or proc.poll() is not None or writer is None:
            info["pending_payloads"] = []
            return

        try:
            dex_in_history = info.get("_history_contains_dex", False)

            if not dex_in_history:
                try:
                    price_data = getattr(self.background_monitor, "price_data", {})
                    if isinstance(price_data, dict):
                        token_prices = price_data.get(token_name, {})
                        if isinstance(token_prices, dict):
                            dex_value = token_prices.get("dex")
                            if dex_value is not None:
                                numeric = float(dex_value)
                                if math.isfinite(numeric):
                                    last_ts = pending[-1]["timestamp"] if pending else time.time()
                                    payload = {
                                        "token": token_name,
                                        "timestamp": last_ts,
                                        "prices": {"dex": numeric},
                                    }
                                    pending.insert(0, payload)
                                    info["_history_contains_dex"] = True
                except Exception:
                    pass

            for payload in pending:
                writer.write(json.dumps(payload) + "\n")
                payload_prices = payload.get("prices")
                if payload_prices:
                    state = self.chart_live_prices.setdefault(token_name, {})
                    state.update(payload_prices)
            writer.flush()
        except Exception as exc:
            info["pending_payloads"] = []
            logger.error("Failed to flush pending snapshots for %s: %s", token_name, exc)
            raise
        else:
            info["pending_payloads"] = []

    def _cleanup_chart_process(self, token_name: str, terminate: bool = True) -> None:
        info = self.chart_processes.pop(token_name, None)
        if not info:
            return

        proc = info.get('proc')
        writer = info.get('stdin')

        try:
            if writer:
                writer.close()
        except Exception:
            pass

        if terminate and proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

        if hasattr(self, 'status_label'):
            self.status_label.config(text=f"Chart closed for {token_name}")
        self.chart_live_prices.pop(token_name, None)
        self._chart_stream_locks.pop(token_name, None)
        self._stop_direct_mexc_stream(token_name)

    def notify_chart_update(self, token_name: str) -> None:
        if not self.use_external_chart:
            return
        if token_name not in self.chart_processes:
            return
        if token_name in self.chart_direct_streams:
            return
        self._chart_update_queue.put(token_name)

    def _flush_chart_updates(self) -> None:
        try:
            while True:
                token_name = self._chart_update_queue.get_nowait()
                if token_name in self.chart_direct_streams:
                    continue
                self._send_snapshot_to_chart(token_name)
        except queue.Empty:
            pass
        finally:
            self.root.after(10, self._flush_chart_updates)

    def forward_chart_tick(self, token_name: str, exchange: str, price: float, timestamp: float) -> None:
        if not self.use_external_chart:
            return
        info = self.chart_processes.get(token_name)
        if not info:
            return

        proc = info.get('proc')
        writer = info.get('stdin')
        if proc is None or writer is None or proc.poll() is not None:
            self._cleanup_chart_process(token_name, terminate=False)
            return

        lock = self._chart_stream_locks.setdefault(token_name, threading.Lock())

        try:
            with lock:
                state = self.chart_live_prices.setdefault(token_name, {})
                state[exchange] = price

                if exchange != 'dex' and 'dex' not in state:
                    dex_price = None
                    try:
                        price_data = getattr(self.background_monitor, "price_data", {})
                        if isinstance(price_data, dict):
                            token_prices = price_data.get(token_name, {})
                            if isinstance(token_prices, dict):
                                dex_price = token_prices.get('dex')
                    except Exception:
                        dex_price = None
                    if dex_price is not None:
                        try:
                            state['dex'] = float(dex_price)
                        except (TypeError, ValueError):
                            pass

                snapshot = {
                    "token": token_name,
                    "timestamp": timestamp,
                    "prices": state.copy(),
                }

                if exchange == 'dex':
                    info["_history_contains_dex"] = True

                if not info.get("history_sent"):
                    pending = info.setdefault("pending_payloads", [])
                    pending.append(snapshot)
                    return

                writer.write(json.dumps(snapshot) + "\n")
                writer.flush()
        except Exception as exc:
            logger.error("Failed to stream tick to chart %s: %s", token_name, exc)
            self._cleanup_chart_process(token_name, terminate=True)

    def _send_snapshot_to_chart(self, token_name: str) -> None:
        if token_name in self.chart_direct_streams:
            return
        info = self.chart_processes.get(token_name)
        if not info:
            return
        proc = info.get('proc')
        if proc is None or proc.poll() is not None:
            self._cleanup_chart_process(token_name, terminate=False)
            return

        snapshot = self._build_chart_snapshot(token_name)
        if not snapshot:
            if token_name in self.chart_processes:
                self.root.after(500, lambda t=token_name: self.notify_chart_update(t))
            return

        writer = info.get('stdin')
        if writer is None:
            self._cleanup_chart_process(token_name, terminate=True)
            return

        lock = self._chart_stream_locks.setdefault(token_name, threading.Lock())

        try:
            with lock:
                prices = snapshot.get("prices")
                if prices:
                    self.chart_live_prices[token_name] = prices.copy()
                if prices and 'dex' in prices:
                    info["_history_contains_dex"] = True
                if not info.get("history_sent"):
                    pending = info.setdefault("pending_payloads", [])
                    pending.append(snapshot)
                    return
                writer.write(json.dumps(snapshot) + "\n")
                writer.flush()
        except Exception as exc:
            logger.error("Failed to send snapshot to chart %s: %s", token_name, exc)
            self._cleanup_chart_process(token_name, terminate=True)

    def _build_chart_snapshot(self, token_name: str):
        price_data = self.background_monitor.price_data.get(token_name)

        prices: Dict[str, float] = {}
        if isinstance(price_data, dict):
            for exchange in self._chart_exchange_order:
                value = price_data.get(exchange)
                if value is None:
                    continue
                try:
                    numeric = float(value)
                except (TypeError, ValueError):
                    continue
                if math.isnan(numeric):
                    continue
                prices[exchange] = numeric

        if not prices:
            cached_row = self._token_row_cache.get(token_name)
            if cached_row and isinstance(cached_row, dict):
                values = cached_row.get('values')
                if isinstance(values, (list, tuple)) and len(values) >= 10:
                    table_values = list(values)[2:2 + len(self._chart_exchange_order)]
                    for exchange, text_value in zip(self._chart_exchange_order, table_values):
                        if not text_value or text_value in {"", "N/A"}:
                            continue
                        try:
                            numeric = float(text_value)
                        except (TypeError, ValueError):
                            continue
                        prices[exchange] = numeric

        if not prices:
            return None

        return {
            "token": token_name,
            "timestamp": time.time(),
            "prices": prices,
        }


class DirectMexcStream:
    """Подключение к MEXC для конкретного токена, чтобы получать сделки без задержки."""

    def __init__(self, token_name: str, symbol: str, forward_callback, logger: logging.Logger):
        self.token_name = token_name
        self.symbol = symbol
        self.forward_callback = forward_callback
        self.logger = logger
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._ws: Optional[websocket.WebSocketApp] = None

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(
            target=self._run,
            name=f"mexc-direct-{self.token_name}",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        ws = self._ws
        if ws:
            try:
                ws.keep_running = False
                ws.close()
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            try:
                self._thread.join(timeout=1.5)
            except Exception:
                pass
        self._thread = None
        self._ws = None

    def _run(self) -> None:
        while self._running:
            try:
                def on_message(ws, message):
                    self._handle_message(message)

                def on_open(ws):
                    self._subscribe(ws)

                def on_error(ws, error):
                    if self.logger:
                        self.logger.debug("Direct MEXC error for %s: %s", self.token_name, error)

                def on_close(ws, close_status_code, close_msg):
                    if self.logger:
                        self.logger.debug("Direct MEXC closed for %s", self.token_name)

                self._ws = websocket.WebSocketApp(
                    "wss://contract.mexc.com/edge",
                    on_message=on_message,
                    on_error=on_error,
                    on_close=on_close,
                    on_open=on_open,
                )
                self._ws.run_forever(ping_interval=20, ping_timeout=10)
            except Exception as exc:
                if self.logger:
                    self.logger.error("Direct MEXC run error for %s: %s", self.token_name, exc)
            finally:
                self._ws = None
                if self._running:
                    time.sleep(2.0)

    def _subscribe(self, ws) -> None:
        try:
            subscribe_ticker = {
                "method": "sub.ticker",
                "param": {"symbol": self.symbol},
            }
            ws.send(json.dumps(subscribe_ticker))

            subscribe_deal = {
                "method": "sub.deal",
                "param": {"symbol": self.symbol},
            }
            ws.send(json.dumps(subscribe_deal))
            if self.logger:
                self.logger.debug("Direct MEXC subscribed for %s (%s)", self.token_name, self.symbol)
        except Exception as exc:
            if self.logger:
                self.logger.error("Direct MEXC subscribe failed for %s: %s", self.token_name, exc)

    def _handle_message(self, message: str) -> None:
        try:
            data = json.loads(message)
        except Exception:
            return

        channel = data.get("channel")
        payload = data.get("data")
        if channel == "push.ticker" and isinstance(payload, dict):
            price_str = payload.get("lastPrice") or payload.get("last")
            self._forward(price_str)
        elif channel == "push.deal" and isinstance(payload, list) and payload:
            last_deal = payload[-1]
            price_str = last_deal.get("price") or last_deal.get("p")
            self._forward(price_str)

    def _forward(self, raw_price) -> None:
        if raw_price is None:
            return
        try:
            price = float(raw_price)
        except (TypeError, ValueError):
            return
        if price <= 0:
            return
        try:
            self.forward_callback(self.token_name, 'mexc', price, time.time())
        except Exception as exc:
            if self.logger:
                self.logger.debug("Direct MEXC forward error for %s: %s", self.token_name, exc)
