"""
Улучшенная версия BackgroundMonitor с интеграцией DEX WebSocket
Добавляет реальное время обновления DEX данных
"""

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
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
import os
import queue
import pyperclip
from collections import deque  # ОПТИМИЗАЦИЯ: для быстрой работы с историей

from .dex_ws_manager import DexToken, DexWebsocketManager

logger = logging.getLogger(__name__)

class EnhancedBackgroundMonitor:
    """Улучшенный фоновый мониторинг с DEX WebSocket поддержкой"""
    
    def __init__(self, parent_gui):
        self.parent_gui = parent_gui
        self.running = False
        self.monitor_thread = None
        self.tokens_data = []
        self.price_data = {}  # {token_name: {'mexc': price, 'binance': price, 'bybit': price, 'okx': price, 'bitget': price, 'dex': price, 'last_update': timestamp}}
        self.spread_threshold = 5.0  # Порог спреда в процентах
        self.alert_reset_threshold = 3.0  # Порог сброса состояния алерта (ниже этого значения сбрасываем флаг)
        self.monitor_interval = 2.0  # Интервал проверки в секундах
        self.auto_open_charts = True  # Автоматически открывать графики
        self.disable_alerts = True  # Отключить алерты о высоком спреде (по умолчанию выключены)
        self.opened_charts = set()  # Множество уже открытых графиков для избежания дублирования
        self.blacklisted_tokens = set()  # Черный список токенов
        self.blacklist_file = 'blacklist.json'  # Файл для сохранения черного списка
        self.sent_alerts = set()  # Множество уже отправленных алертов (для обратной совместимости)
        # Состояние алертов с гистерезисом: ключ = f"{token_name}_{exchange1}_{exchange2}", значение = True/False
        # True = алерт уже отправлен, False = можно отправлять новый алерт
        self.alert_state = {}  # {f"{token_name}_{exchange1}_{exchange2}": bool}
        
        # Глобальное состояние алертов для токенов: ключ = token_name, значение = timestamp последнего алерта
        # Используется для предотвращения отправки нескольких алертов для одного токена одновременно
        self.token_alert_timestamps = {}  # {token_name: timestamp}
        self.token_alert_cooldown = 5.0  # Минимальный интервал между алертами для одного токена (секунды)
        self._alert_lock = threading.Lock()  # Блокировка для атомарной проверки и установки состояния
        
        # Маппинги для нового формата JSON (exchange_symbol -> token_name)
        self.binance_symbol_to_token = {}  # {'BTCUSDT': 'BTC'}
        self.mexc_symbol_to_token = {}     # {'BTC_USDT': 'BTC'}
        self.bybit_symbol_to_token = {}    # {'BTCUSDT': 'BTC'}
        self.okx_symbol_to_token = {}      # {'BTC-USDT-SWAP': 'BTC'}
        self.bitget_symbol_to_token = {}   # {'BTCUSDT': 'BTC'}
        self.gate_symbol_to_token = {}     # {'BTC_USDT': 'BTC'}
        self.bingx_symbol_to_token = {}    # {'BTC-USDT': 'BTC'}
        
        # ОПТИМИЗАЦИЯ: Одно подключение на биржу вместо отдельного для каждого токена
        self.exchange_connections = {}  # {exchange: websocket}
        self.exchange_threads = {}  # {exchange: thread}
        self.subscribed_symbols = {}  # {exchange: set of symbols}
        
        # Очередь для передачи данных в GUI поток (ограничиваем размер)
        self.gui_queue = queue.Queue(maxsize=100)
        
        # История данных для всех токенов (30 минут для более детальной истории)
        self.history_data = {}  # {token_name: {'times': [], 'mexc_prices': [], 'binance_prices': [], 'gate_prices': [], 'dex_prices': []}}
        self.history_duration = 30 * 60  # 30 минут в секундах
        
        # ОПТИМИЗАЦИЯ: Ограничение на количество мониторимых токенов
        self.max_monitored_tokens = 2000  # Увеличено с 1000 до 2000
        self.monitored_tokens = set()  # Список токенов под мониторингом
        
        # Видимость бирж для расчета спредов
        self.exchange_visibility = {
            'mexc': True,
            'binance': True,
            'bybit': True,
            'okx': True,
            'bitget': True,
            'gate': True,
            'bingx': True,
            'dex': True
        }
        
        # Конфигурация бирж для оптимизированных подключений
        self.exchange_configs = {
            'binance': {
                'ws_url': 'wss://fstream.binance.com/ws',
                'ping_message': 'ping',
                'max_symbols_per_connection': 200
            },
            'mexc': {
                'ws_url': 'wss://contract.mexc.com/edge',
                'ping_message': 'ping',
                'max_symbols_per_connection': 200
            },
            'bybit': {
                'ws_url': 'wss://stream.bybit.com/v5/public/linear',
                'ping_message': 'ping',
                'max_symbols_per_connection': 50
            },
            'okx': {
                'ws_url': 'wss://ws.okx.com:8443/ws/v5/public',
                'ping_message': 'ping',
                'max_symbols_per_connection': 240
            },
            'bitget': {
                'ws_url': 'wss://ws.bitget.com/v2/ws/public',
                'ping_message': 'ping',
                'max_symbols_per_connection': 100
            },
            'gate': {
                'ws_url': 'wss://fx-ws.gateio.ws/v4/ws/usdt',
                'ping_message': None,
                'max_symbols_per_connection': 200
            },
            'bingx': {
                'ws_url': 'wss://open-api-swap.bingx.com/swap-market',
                'ping_message': 'ping',
                'max_symbols_per_connection': 200
            }
        }
        
        # DEX WebSocket manager (OKX Web3)
        self.dex_ws_manager = DexWebsocketManager(self._handle_dex_price)
        self.dex_tokens: list[DexToken] = []
        
        # Загружаем черный список при инициализации
        self.load_blacklist()
        
        logger.info("Enhanced background monitor with DEX WebSocket initialized")
    
    def start_monitoring(self):
        """Запуск улучшенного мониторинга с DEX WebSocket"""
        if self.running:
            logger.warning("Enhanced monitoring is already running")
            return
        
        self.load_tokens()
        if not self.tokens_data:
            logger.warning("No tokens to monitor")
            return
        
        self.running = True
        
        # ОПТИМИЗАЦИЯ: Создаем единые подключения для всех бирж
        self._create_optimized_connections()
        
        self.monitor_thread = threading.Thread(target=self.enhanced_monitor_loop, daemon=True)
        self.monitor_thread.start()

        logger.info(f"Started ENHANCED monitoring for {len(self.tokens_data)} tokens with DEX WebSocket support")
    
    def stop_monitoring(self):
        """Остановка улучшенного мониторинга"""
        if not self.running:
            return
        
        logger.info("Stopping ENHANCED background monitoring...")
        self.running = False
        
        # DEX WebSocket менеджер УДАЛЕН
        # self.dex_websocket_manager.stop()
        
        # ОПТИМИЗАЦИЯ: Закрываем единые подключения по биржам
        for exchange, ws in list(self.exchange_connections.items()):
            try:
                if ws:
                    ws.close()
                    logger.info(f"Closed WebSocket for {exchange.upper()}")
            except Exception as e:
                logger.error(f"Error closing WebSocket for {exchange}: {e}")
        
        # Очищаем соединения
        self.exchange_connections.clear()
        self.exchange_threads.clear()
        self.subscribed_symbols.clear()
        
        # Останавливаем основной поток мониторинга
        if self.monitor_thread and self.monitor_thread.is_alive():
            self.monitor_thread.join(timeout=3)
            if self.monitor_thread.is_alive():
                logger.warning("Monitor thread did not stop gracefully")
        
        # Очищаем все данные
        self.price_data.clear()
        self.history_data.clear()
        self.dex_ws_manager.stop()
        self.dex_tokens = []
        
        logger.info("Enhanced background monitoring stopped")
    
    def enhanced_monitor_loop(self):
        """EVENT-DRIVEN мониторинг - цены обновляются только при получении данных с WebSocket"""
        logger.info("Started EVENT-DRIVEN monitoring loop (no polling)")
        
        tokens_to_monitor = self.tokens_data[:self.max_monitored_tokens]
        self.monitored_tokens = set([token['name'] for token in tokens_to_monitor])
        
        logger.info(f"Monitoring {len(tokens_to_monitor)} tokens in EVENT-DRIVEN mode")
        logger.info("✅ All price updates are event-driven via WebSocket callbacks")
        logger.info("✅ Spread checks happen immediately on price changes")
        logger.info("✅ Optimized spread checking: only updated exchange pairs (3x faster)")
        logger.info("✅ No polling - CPU usage minimized")
        
        # Просто ждём пока running = True, вся работа делается в WebSocket коллбэках
        while self.running:
            try:
                # Спим долго - вся работа идёт через WebSocket коллбэки в _update_token_price()
                time.sleep(10)
                
            except Exception as e:
                logger.error(f"Error in monitor loop: {e}")
                time.sleep(5)
        
        logger.info("EVENT-DRIVEN monitoring stopped")
    
    def check_all_spreads_batch(self):
        """DEPRECATED: Спреды проверяются event-driven в _update_token_price()"""
        # Этот метод больше не нужен - спреды проверяются при каждом обновлении цены
        # через _check_spreads_for_token() который вызывается из _update_token_price()
        pass
    
    def get_batch_prices(self):
        """Получает цены всех токенов пакетно с бирж"""
        try:
            # Получаем все цены с каждой биржи одним запросом
            binance_all_prices = self.get_binance_all_prices()
            mexc_all_prices = self.get_mexc_all_prices()
            bybit_all_prices = self.get_bybit_all_prices()
            okx_all_prices = self.get_okx_all_prices()
            bitget_all_prices = self.get_bitget_all_prices()
            gate_all_prices = self.get_gate_all_prices()
            bingx_all_prices = self.get_bingx_all_prices()
            
            current_time = time.time()
            
            # Обновляем ВСЕ токены сразу
            for token in self.tokens_data[:self.max_monitored_tokens]:
                token_name = token['name']
                
                # Инициализируем структуру данных если нужно
                if token_name not in self.price_data:
                    self.price_data[token_name] = {
                        'mexc': None,
                        'binance': None,
                        'bybit': None,
                        'okx': None,
                        'bitget': None,
                        'gate': None,
                        'bingx': None,
                        'dex': None,
                        'mexc_time': 0,
                        'binance_time': 0,
                        'bybit_time': 0,
                        'okx_time': 0,
                        'bitget_time': 0,
                        'gate_time': 0,
                        'bingx_time': 0,
                        'dex_time': 0
                    }
                
                # Обновляем цены из общих списков
                if token_name in binance_all_prices:
                    self.price_data[token_name]['binance'] = binance_all_prices[token_name]
                    self.price_data[token_name]['binance_time'] = current_time
                if token_name in mexc_all_prices:
                    self.price_data[token_name]['mexc'] = mexc_all_prices[token_name]
                    self.price_data[token_name]['mexc_time'] = current_time
                if token_name in bybit_all_prices:
                    self.price_data[token_name]['bybit'] = bybit_all_prices[token_name]
                    self.price_data[token_name]['bybit_time'] = current_time
                if token_name in okx_all_prices:
                    self.price_data[token_name]['okx'] = okx_all_prices[token_name]
                    self.price_data[token_name]['okx_time'] = current_time
                if token_name in bitget_all_prices:
                    self.price_data[token_name]['bitget'] = bitget_all_prices[token_name]
                    self.price_data[token_name]['bitget_time'] = current_time
                if token_name in gate_all_prices:
                    self.price_data[token_name]['gate'] = gate_all_prices[token_name]
                    self.price_data[token_name]['gate_time'] = current_time
                if token_name in bingx_all_prices:
                    self.price_data[token_name]['bingx'] = bingx_all_prices[token_name]
                    self.price_data[token_name]['bingx_time'] = current_time
                
                # DEX цены обновляются через WebSocket менеджер
                # Нет необходимости в отдельном опросе
            
            # Отправляем сигнал для обновления ВСЕЙ таблицы сразу
            try:
                self.gui_queue.put_nowait({
                    'type': 'batch_update',
                    'message': 'All prices updated'
                })
            except queue.Full:
                logger.debug("GUI queue is full, skipping batch update")
                
        except Exception as e:
            logger.error(f"Ошибка пакетного получения цен: {e}")
    
    def get_dex_price(self, token_name):
        """Получение DEX цены через OKX парсинг"""
        # DEX WebSocket УДАЛЕН - используем OKX парсинг
        return None  # Метод не используется
    
    def get_connection_stats(self):
        """Получает статистику подключений включая DEX WebSocket"""
        # Считаем активные WebSocket подключения (может быть несколько на биржу)
        active_connections = len([ws for ws in self.exchange_connections.values() if hasattr(ws, 'sock') and ws.sock])
        total_symbols = sum(len(symbols) for symbols in self.subscribed_symbols.values())
        
        # Считаем уникальные биржи
        unique_exchanges = set()
        for key in self.exchange_connections.keys():
            exchange_name = key.split('_')[0]  # Извлекаем имя биржи из 'binance_0', 'bybit_1' и т.д.
            unique_exchanges.add(exchange_name)
        
        # DEX WebSocket УДАЛЕН
        # dex_status = self.dex_websocket_manager.get_connection_status()
        dex_connections = 0  # DEX WebSocket удален
        dex_status = 'disabled'  # DEX WebSocket удален
        
        return {
            'active_connections': active_connections,
            'total_exchanges': len(unique_exchanges),
            'total_connections': len(self.exchange_connections),
            'total_symbols': total_symbols,
            'monitored_tokens': len(self.monitored_tokens),
            'dex_connections': dex_connections,
            'dex_status': dex_status
        }
    
    # Остальные методы остаются такими же, как в оригинальном BackgroundMonitor
    # (get_binance_all_prices, get_mexc_all_prices, etc.)
    
    def get_binance_all_prices(self):
        """Получает ВСЕ цены с Binance одним запросом"""
        try:
            url = "https://fapi.binance.com/fapi/v1/ticker/price"
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                prices = {}
                for item in data:
                    symbol = item['symbol']
                    # Используем маппинг для получения имени токена
                    token_name = self.binance_symbol_to_token.get(symbol)
                    if token_name:
                        prices[token_name] = float(item['price'])
                logger.info(f"Получено {len(prices)} цен с Binance")
                return prices
        except Exception as e:
            logger.error(f"Ошибка получения всех цен Binance: {e}")
        return {}
    
    def get_mexc_all_prices(self):
        """Получает ВСЕ цены с MEXC одним запросом"""
        try:
            url = "https://contract.mexc.com/api/v1/contract/ticker"
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                prices = {}
                if data.get('code') == 0:
                    for item in data.get('data', []):
                        symbol = item.get('symbol', '').replace('_USDT', 'USDT')
                        # Используем маппинг для получения имени токена
                        token_name = self.mexc_symbol_to_token.get(symbol)
                        if token_name:
                            prices[token_name] = float(item.get('lastPrice', 0))
                logger.info(f"Получено {len(prices)} цен с MEXC")
                return prices
        except Exception as e:
            logger.error(f"Ошибка получения всех цен MEXC: {e}")
        return {}
    
    def get_bybit_all_prices(self):
        """Получает ВСЕ цены с Bybit одним запросом"""
        try:
            url = "https://api.bybit.com/v5/market/tickers?category=linear"
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                prices = {}
                if data.get('retCode') == 0:
                    for item in data.get('result', {}).get('list', []):
                        symbol = item.get('symbol', '')
                        # Используем маппинг для получения имени токена
                        token_name = self.bybit_symbol_to_token.get(symbol)
                        if token_name:
                            prices[token_name] = float(item.get('lastPrice', 0))
                logger.info(f"Получено {len(prices)} цен с Bybit")
                return prices
        except Exception as e:
            logger.error(f"Ошибка получения всех цен Bybit: {e}")
        return {}
    
    def get_okx_all_prices(self):
        """Получает ВСЕ цены с OKX одним запросом"""
        try:
            url = "https://www.okx.com/api/v5/market/tickers?instType=SWAP"
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                prices = {}
                if data.get('code') == '0':
                    for item in data.get('data', []):
                        inst_id = item.get('instId', '')
                        # Используем маппинг для получения имени токена
                        token_name = self.okx_symbol_to_token.get(inst_id)
                        if token_name:
                            prices[token_name] = float(item.get('last', 0))
                logger.info(f"Получено {len(prices)} цен с OKX")
                return prices
        except Exception as e:
            logger.error(f"Ошибка получения всех цен OKX: {e}")
        return {}
    
    def get_bitget_all_prices(self):
        """Получает ВСЕ цены с Bitget одним запросом"""
        try:
            url = "https://api.bitget.com/api/v2/mix/market/tickers?productType=USDT-FUTURES"
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                prices = {}
                if data.get('code') == '00000':
                    for item in data.get('data', []):
                        symbol = item.get('symbol', '')
                        # Используем маппинг для получения имени токена
                        token_name = self.bitget_symbol_to_token.get(symbol)
                        if token_name:
                            prices[token_name] = float(item.get('lastPr', 0))
                logger.info(f"Получено {len(prices)} цен с Bitget")
                return prices
        except Exception as e:
            logger.error(f"Ошибка получения всех цен Bitget: {e}")
        return {}
    
    def get_gate_all_prices(self):
        """Получает ВСЕ цены с Gate.io одним запросом"""
        try:
            url = "https://api.gateio.ws/api/v4/futures/usdt/tickers"
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                prices = {}
                if isinstance(data, list):
                    for item in data:
                        contract = item.get('contract', '')
                        token_name = self.gate_symbol_to_token.get(contract)
                        price_str = item.get('last') or item.get('last_price')
                        if token_name and price_str:
                            try:
                                prices[token_name] = float(price_str)
                            except ValueError:
                                continue
                logger.info(f"Получено {len(prices)} цен с Gate.io")
                return prices
        except Exception as e:
            logger.error(f"Ошибка получения всех цен Gate.io: {e}")
        return {}

    def get_bingx_all_prices(self):
        """Получает ВСЕ цены с BingX одним запросом"""
        try:
            url = "https://open-api.bingx.com/openApi/swap/v2/quote/ticker"
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                prices = {}
                if data.get('code') == 0:
                    for item in data.get('data', []):
                        symbol = item.get('symbol', '')
                        # Используем маппинг для получения имени токена
                        token_name = self.bingx_symbol_to_token.get(symbol)
                        if token_name:
                            prices[token_name] = float(item.get('lastPrice', 0))
                logger.info(f"Получено {len(prices)} цен с BingX")
                return prices
        except Exception as e:
            logger.error(f"Ошибка получения всех цен BingX: {e}")
        return {}
    
    # Остальные методы из оригинального BackgroundMonitor...
    # (load_tokens, update_history, check_spread, etc.)
    
    def load_tokens(self):
        """Загрузка токенов из JSON файла"""
        try:
            # Используем файл токенов из GUI
            token_file = self.parent_gui.current_json_file
            
            if os.path.exists(token_file):
                with open(token_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self.tokens_data = data.get('tokens', [])
                    logger.warning(f"[OK] Loaded {len(self.tokens_data)} tokens from {token_file}")
                    print(f"[OK] Loaded {len(self.tokens_data)} tokens from {token_file}")
                    
                    # Создаем маппинги для нового формата JSON
                    self._build_exchange_mappings()
                    self._build_dex_token_list()
            else:
                self.tokens_data = []
                logger.warning(f"[WARNING] Token file not found: {token_file}")
                print(f"[WARNING] Token file not found: {token_file}")
        except Exception as e:
            logger.error(f"[ERROR] Error loading tokens: {e}")
            print(f"[ERROR] Error loading tokens: {e}")
            self.tokens_data = []
    
    def _build_exchange_mappings(self):
        """Создает маппинги символов бирж к именам токенов"""
        # Очищаем старые маппинги
        self.binance_symbol_to_token.clear()
        self.mexc_symbol_to_token.clear()
        self.bybit_symbol_to_token.clear()
        self.okx_symbol_to_token.clear()
        self.bitget_symbol_to_token.clear()
        self.gate_symbol_to_token.clear()
        self.bingx_symbol_to_token.clear()
        
        for token in self.tokens_data:
            token_name = token.get('name')
            if not token_name:
                continue
                
            # Binance
            if 'binance' in token and token['binance']:
                binance_symbol = token['binance']
                self.binance_symbol_to_token[f"{binance_symbol}USDT"] = token_name
            else:
                self.binance_symbol_to_token[f"{token_name}USDT"] = token_name
                
            # MEXC (преобразуем _USDT в USDT, так как WebSocket преобразует перед маппингом)
            if 'mexc' in token and token['mexc']:
                mexc_symbol = token['mexc']
                self.mexc_symbol_to_token[f"{mexc_symbol}USDT"] = token_name
            else:
                self.mexc_symbol_to_token[f"{token_name}USDT"] = token_name
                
            # Bybit
            if 'bybit' in token and token['bybit']:
                bybit_symbol = token['bybit']
                self.bybit_symbol_to_token[f"{bybit_symbol}USDT"] = token_name
            else:
                self.bybit_symbol_to_token[f"{token_name}USDT"] = token_name
                
            # OKX
            if 'okx' in token and token['okx']:
                okx_symbol = token['okx']
                self.okx_symbol_to_token[f"{okx_symbol}-USDT-SWAP"] = token_name
            else:
                self.okx_symbol_to_token[f"{token_name}-USDT-SWAP"] = token_name
                
            # Bitget
            if 'bitget' in token and token['bitget']:
                bitget_symbol = token['bitget']
                self.bitget_symbol_to_token[f"{bitget_symbol}USDT"] = token_name
            else:
                self.bitget_symbol_to_token[f"{token_name}USDT"] = token_name
                
            # Gate.io
            if 'gate' in token and token['gate']:
                gate_symbol = str(token['gate']).upper()
                if gate_symbol.endswith('_USDT') or gate_symbol.endswith('USDT'):
                    self.gate_symbol_to_token[gate_symbol] = token_name
                else:
                    self.gate_symbol_to_token[f"{gate_symbol}_USDT"] = token_name
            else:
                self.gate_symbol_to_token[f"{token_name}_USDT"] = token_name
                
            # BingX
            if 'bingx' in token and token['bingx']:
                bingx_symbol = str(token['bingx']).upper()
                # Если символ уже в формате XXX-USDT, не добавляем суффикс
                if "-USDT" in bingx_symbol or bingx_symbol.endswith("USDT"):
                    self.bingx_symbol_to_token[bingx_symbol] = token_name
                else:
                    self.bingx_symbol_to_token[f"{bingx_symbol}-USDT"] = token_name
            else:
                self.bingx_symbol_to_token[f"{token_name}-USDT"] = token_name
        
        logger.info(f"Built exchange mappings: Binance={len(self.binance_symbol_to_token)}, MEXC={len(self.mexc_symbol_to_token)}, Bybit={len(self.bybit_symbol_to_token)}, OKX={len(self.okx_symbol_to_token)}, Bitget={len(self.bitget_symbol_to_token)}, Gate={len(self.gate_symbol_to_token)}, BingX={len(self.bingx_symbol_to_token)}")

    def _build_dex_token_list(self):
        """Формирует список токенов, для которых нужно получать DEX цену."""
        tokens: list[DexToken] = []

        for token in self.tokens_data:
            token_name = token.get('name')
            address = str(token.get('address', '') or '').strip()

            if not token_name or not address or address.upper() == 'FUTURES':
                continue

            chain = token.get('chain')
            if chain is not None:
                chain = str(chain).strip() or None

            tokens.append(DexToken(name=token_name, address=address, chain_hint=chain))

        self.dex_tokens = tokens

        # Запускаем DEX WebSocket только если биржа видима
        if tokens and self.exchange_visibility.get('dex', True):
            logger.info(f"Prepared {len(tokens)} tokens for DEX WebSocket streaming")
            self.dex_ws_manager.start(tokens)
        else:
            if not self.exchange_visibility.get('dex', True):
                logger.info("DEX WebSocket disabled (exchange visibility off)")
            else:
                logger.info("No tokens with real addresses for DEX WebSocket streaming")
            self.dex_ws_manager.stop()

    def _handle_dex_price(self, token_name: str, chain_id: str, price: float, source: str) -> None:
        if not self.running:
            return

        try:
            self._update_token_price(token_name, 'dex', price)
        except Exception as exc:  # pragma: no cover - defensive logging
            logger.exception(
                "Failed to process DEX price for %s on chain %s: %s",
                token_name,
                chain_id,
                exc,
            )

    def update_history(self, token_name, mexc_price=None, binance_price=None, bybit_price=None, okx_price=None, bitget_price=None, gate_price=None, bingx_price=None, dex_price=None):
        """
        ОПТИМИЗИРОВАННОЕ обновление истории данных для токена
        
        Использует deque вместо list для O(1) операций вместо O(n).
        Это снижает нагрузку на CPU в 10-100 раз при работе с историей!
        """
        current_time = time.time()
        
        if token_name not in self.history_data:
            # ОПТИМИЗАЦИЯ: используем deque вместо list
            # deque.append() = O(1), deque.popleft() = O(1)
            # list.append() = O(1), list.pop(0) = O(n) ← МЕДЛЕННО!
            # КРИТИЧНО: maxlen=600 (1 минута) вместо 10800 (30 минут) - экономия памяти в 18 раз!
            self.history_data[token_name] = {
                'times': deque(maxlen=600),  # maxlen автоматически удаляет старые
                'mexc_prices': deque(maxlen=600),
                'binance_prices': deque(maxlen=600),
                'bybit_prices': deque(maxlen=600),
                'okx_prices': deque(maxlen=600),
                'bitget_prices': deque(maxlen=600),
                'gate_prices': deque(maxlen=600),
                'bingx_prices': deque(maxlen=600),
                'dex_prices': deque(maxlen=600)
            }
        
        history = self.history_data[token_name]
        
        # Добавляем новые данные (автоматически удаляются старые если maxlen достигнут)
        history['times'].append(current_time)
        history['mexc_prices'].append(mexc_price)
        history['binance_prices'].append(binance_price)
        history['bybit_prices'].append(bybit_price)
        history['okx_prices'].append(okx_price)
        history['bitget_prices'].append(bitget_price)
        history['gate_prices'].append(gate_price)
        history['bingx_prices'].append(bingx_price)
        history['dex_prices'].append(dex_price)
        
        # ОПТИМИЗАЦИЯ: deque с maxlen автоматически удаляет старые элементы
        # Нет необходимости в ручной очистке через pop(0)!
    
    def get_history(self, token_name):
        """Получение истории данных для токена"""
        return self.history_data.get(token_name, {
            'times': deque(),
            'mexc_prices': deque(),
            'binance_prices': deque(),
            'bybit_prices': deque(),
            'okx_prices': deque(),
            'bitget_prices': deque(),
            'gate_prices': deque(),
            'bingx_prices': deque(),
            'dex_prices': deque()
        })
    
    def check_spread(self, token_name, cex_price, dex_price):
        """Проверка спреда между CEX и DEX ценами"""
        if cex_price is None or dex_price is None or cex_price <= 0 or dex_price <= 0:
            return None
        
        spread = ((dex_price - cex_price) / cex_price) * 100
        return spread
    
    def check_all_spreads(self, token_name):
        """Проверяет все спреды для токена"""
        try:
            # Пропускаем токены из черного списка
            if self.is_blacklisted(token_name):
                return
            
            # Получаем цены из price_data
            price_data = self.price_data.get(token_name, {})
            mexc_price = price_data.get('mexc')
            binance_price = price_data.get('binance')
            bybit_price = price_data.get('bybit')
            okx_price = price_data.get('okx')
            bitget_price = price_data.get('bitget')
            bingx_price = price_data.get('bingx')
            dex_price = price_data.get('dex')
            
            # Проверяем все возможные спреды
            prices = {
                'mexc': mexc_price,
                'binance': binance_price,
                'bybit': bybit_price,
                'okx': okx_price,
                'bitget': bitget_price,
                'bingx': bingx_price,
                'dex': dex_price
            }
            
            # Проверяем все пары
            for exchange1, price1 in prices.items():
                if price1 is None or not self.exchange_visibility.get(exchange1, True):
                    continue
                    
                for exchange2, price2 in prices.items():
                    if exchange1 == exchange2 or price2 is None or not self.exchange_visibility.get(exchange2, True):
                        continue
                    
                    if self.should_calculate_spread(exchange1, exchange2):
                        # ИСПРАВЛЕНО: Правильный расчет спреда
                        # Используем меньшую цену как базу (как в оригинальном методе)
                        base_price = min(price1, price2)
                        spread = abs(price1 - price2) / base_price * 100
                        
                        # Дополнительная проверка на разумность цен
                        if price1 > 0 and price2 > 0 and spread < 10000:  # Максимум 10000% спред
                            if spread > 5.0:  # Порог 5%
                                self.check_spread_immediately(token_name, price1, price2, exchange1, exchange2)
                            
        except Exception as e:
            logger.error(f"Ошибка проверки спредов для {token_name}: {e}")
    
    def should_calculate_spread(self, exchange1, exchange2):
        """Проверяет, должны ли две биржи участвовать в расчете спреда"""
        return (self.exchange_visibility.get(exchange1, True) and 
                self.exchange_visibility.get(exchange2, True))
    
    def check_spread_immediately(self, token_name, cex_price, dex_price, exchange1='cex', exchange2='dex'):
        """Немедленная проверка спреда при изменении цены"""
        # Базовая проверка наличия цен
        if not cex_price or not dex_price:
            return
        
        # Проверяем, должны ли эти биржи участвовать в расчете спреда
        if not self.should_calculate_spread(exchange1, exchange2):
            return
        
        # Проверка типов данных
        try:
            cex_price = float(cex_price)
            dex_price = float(dex_price)
        except (TypeError, ValueError):
            logger.warning(f"Некорректный тип цен для {token_name}: {exchange1}={cex_price}, {exchange2}={dex_price}")
            return
        
        # Проверяем разумность цен
        if cex_price <= 0 or dex_price <= 0:
            logger.warning(f"Отрицательные или нулевые цены для {token_name}: {exchange1}={cex_price}, {exchange2}={dex_price}")
            return
        
        if cex_price > 1000000 or dex_price > 1000000:
            logger.warning(f"Подозрительно высокие цены для {token_name}: {exchange1}={cex_price}, {exchange2}={dex_price}")
            return
        
        if cex_price < 0.0000001 or dex_price < 0.0000001:
            logger.warning(f"Подозрительно низкие цены для {token_name}: {exchange1}={cex_price}, {exchange2}={dex_price}")
            return
        
        # Проверка соотношения цен
        price_ratio = max(cex_price, dex_price) / min(cex_price, dex_price)
        if price_ratio > 100:
            logger.warning(f"Подозрительное соотношение цен для {token_name}: {exchange1}={cex_price}, {exchange2}={dex_price} (ratio={price_ratio:.1f}x)")
            return
        
        # Вычисляем спред
        spread = ((dex_price - cex_price) / cex_price) * 100
        abs_spread = abs(spread)
        
        # Проверка на разумность спреда
        if abs_spread > 10000:
            logger.warning(f"Нереальный спред для {token_name}: {abs_spread:.2f}% ({exchange1}={cex_price}, {exchange2}={dex_price})")
            return
        
        # ЛОГИКА ГИСТЕРЕЗИСА ДЛЯ АЛЕРТОВ:
        # 1. Если спред >= порога И состояние == False → отправить алерт, установить состояние = True
        # 2. Если спред >= порога И состояние == True → ничего не делать (уже отправили)
        # 3. Если спред < порога сброса И состояние == True → сбросить состояние = False
        # 4. Если спред < порога сброса И состояние == False → ничего не делать
        
        # Создаем ключ состояния для этой пары токен-биржи
        state_key = f"{token_name}_{exchange1}_{exchange2}"
        
        try:
            # Проверяем, не находится ли токен в черном списке
            if self.is_blacklisted(token_name):
                logger.debug(f"Token {token_name} is blacklisted, skipping alert")
                return
            
            if not self.disable_alerts:
                # Если спред упал ниже порога сброса, сбрасываем состояние
                if abs_spread < self.alert_reset_threshold:
                    with self._alert_lock:
                        if state_key in self.alert_state and self.alert_state[state_key]:
                            self.alert_state[state_key] = False
                            logger.debug(f"Alert state reset for {token_name} ({exchange1} vs {exchange2}) - spread dropped to {abs_spread:.2f}%")
                    return
                
                # Если спред >= порога
                if abs_spread >= self.spread_threshold:
                    # Атомарная проверка состояния, cooldown и установка состояния (защита от race condition)
                    with self._alert_lock:
                        current_alert_state = self.alert_state.get(state_key, False)
                        
                        # Если алерт уже отправляли для этого состояния, пропускаем
                        if current_alert_state:
                            logger.debug(f"Spread still high for {token_name} ({exchange1} vs {exchange2}): {abs_spread:.2f}%, but alert already sent for this pair")
                            return
                        
                        current_time = time.time()
                        last_alert_time = self.token_alert_timestamps.get(token_name, 0)
                        time_since_last_alert = current_time - last_alert_time
                        
                        # Проверяем cooldown для токена
                        if time_since_last_alert < self.token_alert_cooldown:
                            logger.debug(f"Skipping alert for {token_name} - cooldown active ({time_since_last_alert:.2f}s < {self.token_alert_cooldown}s)")
                            return
                        
                        # Устанавливаем состояние ДО отправки сообщения
                        self.alert_state[state_key] = True
                        self.token_alert_timestamps[token_name] = current_time
                        alert_timestamp = current_time
                    
                    # Преобразуем внутренние названия в читаемые (вне блокировки)
                    exchange1_name = self._get_exchange_display_name(exchange1)
                    exchange2_name = self._get_exchange_display_name(exchange2)
                    
                    message = {
                        'type': 'high_spread',
                        'token': token_name,
                        'spread': spread,
                        'price1': cex_price,
                        'price2': dex_price,
                        'exchange1': exchange1_name,
                        'exchange2': exchange2_name,
                        'timestamp': alert_timestamp
                    }
                    self.gui_queue.put(message)
                    
                    # Для обратной совместимости добавляем в sent_alerts (вне блокировки)
                    alert_key = f"{token_name}_{exchange1}_{exchange2}_alert"
                    self.sent_alerts.add(alert_key)
                    
                    logger.info(f"High spread alert triggered ({exchange1_name} vs {exchange2_name}): {token_name} - {spread:.2f}% (state set to True, cooldown: {self.token_alert_cooldown}s)")
        except Exception as e:
            logger.error(f"Error in immediate spread check: {e}")
    
    def _get_exchange_display_name(self, exchange):
        """Преобразует внутреннее название биржи в читаемое"""
        exchange_names = {
            'mexc': 'MEXC',
            'binance': 'Binance',
            'bybit': 'Bybit',
            'okx': 'OKX',
            'bitget': 'Bitget',
            'gate': 'Gate',
            'bingx': 'BingX',
            'dex': 'DEX',
            'cex': 'CEX'
        }
        return exchange_names.get(exchange, exchange.upper())
    
    def add_to_blacklist(self, token_name):
        """Добавить токен в черный список"""
        self.blacklisted_tokens.add(token_name)
        self.save_blacklist()
        logger.info(f"Token {token_name} added to blacklist")
    
    def remove_from_blacklist(self, token_name):
        """Удалить токен из черного списка"""
        self.blacklisted_tokens.discard(token_name)
        self.save_blacklist()
        logger.info(f"Token {token_name} removed from blacklist")
    
    def is_blacklisted(self, token_name):
        """Проверить, находится ли токен в черном списке"""
        return token_name in self.blacklisted_tokens
    
    def get_blacklisted_tokens(self):
        """Получить список токенов в черном списке"""
        return list(self.blacklisted_tokens)
    
    def load_blacklist(self):
        """Загрузка черного списка из файла"""
        try:
            if os.path.exists(self.blacklist_file):
                with open(self.blacklist_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self.blacklisted_tokens = set(data.get('blacklisted_tokens', []))
                    logger.info(f"Loaded blacklist with {len(self.blacklisted_tokens)} tokens")
            else:
                self.blacklisted_tokens = set()
                logger.info("No blacklist file found, starting with empty blacklist")
        except Exception as e:
            logger.error(f"Error loading blacklist: {e}")
            self.blacklisted_tokens = set()
    
    def save_blacklist(self):
        """Сохранение черного списка в файл"""
        try:
            data = {
                'blacklisted_tokens': list(self.blacklisted_tokens),
                'last_updated': time.time()
            }
            with open(self.blacklist_file, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            logger.info(f"Blacklist saved with {len(self.blacklisted_tokens)} tokens")
        except Exception as e:
            logger.error(f"Error saving blacklist: {e}")
    
    def update_settings(self, spread_threshold=None, monitor_interval=None, auto_open_charts=None, disable_alerts=None, max_tokens=None, alert_reset_threshold=None):
        """Обновление настроек мониторинга"""
        if spread_threshold is not None:
            self.spread_threshold = spread_threshold
        if alert_reset_threshold is not None:
            self.alert_reset_threshold = alert_reset_threshold
        if monitor_interval is not None:
            self.monitor_interval = monitor_interval
        if auto_open_charts is not None:
            self.auto_open_charts = auto_open_charts
        if max_tokens is not None:
            self.max_monitored_tokens = max_tokens
            logger.info(f"Max monitored tokens updated to {max_tokens}")
        if disable_alerts is not None:
            self.disable_alerts = disable_alerts
        logger.info(f"Monitor settings updated: threshold={self.spread_threshold}%, reset_threshold={self.alert_reset_threshold}%, interval={self.monitor_interval}s, auto_open={self.auto_open_charts}, disable_alerts={self.disable_alerts}")
    
    # Методы для создания оптимизированных подключений (из оригинального BackgroundMonitor)
    def update_exchange_visibility(self, exchange_visibility):
        """Обновление видимости бирж и управление WebSocket соединениями"""
        old_visibility = self.exchange_visibility.copy()
        self.exchange_visibility = exchange_visibility.copy()
        logger.info(f"Exchange visibility updated: {self.exchange_visibility}")
        
        # Если мониторинг не запущен, просто обновляем видимость
        if not self.running:
            return
        
        # Определяем какие биржи нужно отключить, а какие подключить
        exchanges_to_disconnect = []
        exchanges_to_connect = []
        
        for exchange in self.exchange_configs.keys():
            was_visible = old_visibility.get(exchange, True)
            is_visible = exchange_visibility.get(exchange, True)
            
            if was_visible and not is_visible:
                # Биржа стала невидимой - нужно отключить
                exchanges_to_disconnect.append(exchange)
            elif not was_visible and is_visible:
                # Биржа стала видимой - нужно подключить
                exchanges_to_connect.append(exchange)
        
        # Отключаем WebSocket соединения для невидимых бирж
        for exchange in exchanges_to_disconnect:
            self._disconnect_exchange_connections(exchange)
        
        # Подключаем WebSocket соединения для видимых бирж
        if exchanges_to_connect:
            # Создаем соединения только для новых видимых бирж
            self._create_connections_for_exchanges(exchanges_to_connect)
        
        # Управление DEX WebSocket
        was_dex_visible = old_visibility.get('dex', True)
        is_dex_visible = exchange_visibility.get('dex', True)
        if was_dex_visible and not is_dex_visible:
            # DEX стал невидимым - останавливаем WebSocket менеджер
            logger.info("Stopping DEX WebSocket (visibility disabled)")
            self.dex_ws_manager.stop()
        elif not was_dex_visible and is_dex_visible:
            # DEX стал видимым - запускаем WebSocket менеджер
            logger.info("Starting DEX WebSocket (visibility enabled)")
            if self.running and self.tokens_data:
                # Создаем список токенов для DEX
                dex_tokens = []
                for token in self.tokens_data[:self.max_monitored_tokens]:
                    if 'address' in token and 'chain' in token:
                        from .dex_ws_manager import DexToken
                        dex_tokens.append(DexToken(
                            name=token['name'],
                            address=token['address'],
                            chain_hint=token.get('chain')
                        ))
                if dex_tokens:
                    self.dex_ws_manager.start(dex_tokens)
    
    def _disconnect_exchange_connections(self, exchange):
        """Отключает все WebSocket соединения для биржи"""
        try:
            # Находим все соединения для этой биржи (могут быть несколько батчей)
            connection_keys_to_close = [
                key for key in self.exchange_connections.keys() 
                if key.startswith(f"{exchange}_")
            ]
            
            for connection_key in connection_keys_to_close:
                ws = self.exchange_connections.get(connection_key)
                if ws:
                    try:
                        logger.info(f"Closing WebSocket connection {connection_key} (exchange visibility disabled)")
                        ws.keep_running = False
                        ws.close()
                    except Exception as e:
                        logger.error(f"Error closing WebSocket {connection_key}: {e}")
                    finally:
                        # Удаляем из словарей
                        self.exchange_connections.pop(connection_key, None)
                        self.exchange_threads.pop(connection_key, None)
                        self.subscribed_symbols.pop(connection_key, None)
        except Exception as e:
            logger.error(f"Error disconnecting exchange {exchange}: {e}")
    
    def _create_connections_for_exchanges(self, exchanges):
        """Создает WebSocket соединения для указанных бирж"""
        tokens_to_monitor = self.tokens_data[:self.max_monitored_tokens]
        
        for exchange in exchanges:
            if exchange not in self.exchange_configs:
                continue
            
            if not self.exchange_visibility.get(exchange, True):
                continue
            
            # Форматируем символы в зависимости от биржи
            symbols = []
            for token in tokens_to_monitor:
                # Получаем имя токена для биржи (если есть отдельное поле, иначе используем 'name')
                token_symbol = token.get(exchange, token['name'])
                
                if exchange == 'mexc':
                    symbols.append(f"{token_symbol}_USDT")
                elif exchange == 'okx':
                    symbols.append(f"{token_symbol}-USDT-SWAP")
                elif exchange == 'bitget':
                    symbols.append(f"{token_symbol}USDT")
                elif exchange == 'gate':
                    ts = str(token_symbol).upper()
                    if ts.endswith('_USDT') or ts.endswith('USDT'):
                        symbols.append(ts)
                    else:
                        symbols.append(f"{ts}_USDT")
                elif exchange == 'bingx':
                    ts = str(token_symbol).upper()
                    # Если уже полный символ (например BTC-USDT), используем как есть
                    if "-USDT" in ts or ts.endswith("USDT"):
                        symbols.append(ts)
                    else:
                        symbols.append(f"{ts}-USDT")
                else:
                    symbols.append(f"{token_symbol}USDT")
            
            # Разбиваем на батчи если токенов больше чем max_symbols_per_connection
            max_per_conn = self.exchange_configs[exchange]['max_symbols_per_connection']
            
            if len(symbols) <= max_per_conn:
                self._create_single_exchange_connection(exchange, symbols, batch_id=0)
            else:
                num_batches = (len(symbols) + max_per_conn - 1) // max_per_conn
                for batch_id in range(num_batches):
                    start_idx = batch_id * max_per_conn
                    end_idx = min(start_idx + max_per_conn, len(symbols))
                    batch_symbols = symbols[start_idx:end_idx]
                    self._create_single_exchange_connection(exchange, batch_symbols, batch_id=batch_id)
    
    def _create_optimized_connections(self):
        """Создает единые подключения для всех бирж"""
        tokens_to_monitor = self.tokens_data[:self.max_monitored_tokens]
        
        # Создание подключений только для видимых бирж
        for exchange in self.exchange_configs.keys():
            if self.exchange_visibility.get(exchange, True):
                # Форматируем символы в зависимости от биржи
                # ИСПРАВЛЕНО: используем правильное поле из JSON для каждой биржи
                symbols = []
                for token in tokens_to_monitor:
                    # Получаем имя токена для биржи (если есть отдельное поле, иначе используем 'name')
                    token_symbol = token.get(exchange, token['name'])
                    
                    if exchange == 'mexc':
                        symbols.append(f"{token_symbol}_USDT")
                    elif exchange == 'okx':
                        symbols.append(f"{token_symbol}-USDT-SWAP")
                    elif exchange == 'bitget':
                        symbols.append(f"{token_symbol}USDT")
                    elif exchange == 'gate':
                        ts = str(token_symbol).upper()
                        if ts.endswith('_USDT') or ts.endswith('USDT'):
                            symbols.append(ts)
                        else:
                            symbols.append(f"{ts}_USDT")
                    elif exchange == 'bingx':
                        ts = str(token_symbol).upper()
                        # Если уже полный символ (например BTC-USDT), используем как есть
                        if "-USDT" in ts or ts.endswith("USDT"):
                            symbols.append(ts)
                        else:
                            symbols.append(f"{ts}-USDT")
                    else:
                        symbols.append(f"{token_symbol}USDT")
                
                # Разбиваем на батчи если токенов больше чем max_symbols_per_connection
                max_per_conn = self.exchange_configs[exchange]['max_symbols_per_connection']
                
                if len(symbols) <= max_per_conn:
                    self._create_single_exchange_connection(exchange, symbols, batch_id=0)
                else:
                    num_batches = (len(symbols) + max_per_conn - 1) // max_per_conn
                    for batch_id in range(num_batches):
                        start_idx = batch_id * max_per_conn
                        end_idx = min(start_idx + max_per_conn, len(symbols))
                        batch_symbols = symbols[start_idx:end_idx]
                        self._create_single_exchange_connection(exchange, batch_symbols, batch_id=batch_id)
    
    def _create_single_exchange_connection(self, exchange, symbols, batch_id=0):
        """Создает единое подключение для биржи со всеми символами"""
        config = self.exchange_configs[exchange]
        connection_key = f"{exchange}_{batch_id}"
        
        def on_message(ws, message):
            self._handle_exchange_message(exchange, message)
        
        def on_error(ws, error):
            logger.error(f"{exchange.upper()} #{batch_id} WebSocket error: {error}")
        
        def on_close(ws, close_status_code, close_msg):
            if self.running:
                self._create_single_exchange_connection(exchange, symbols, batch_id)
        
        def on_open(ws):
            self._subscribe_to_all_symbols(exchange, symbols, batch_id)
        
        def run_websocket():
            try:
                ws = websocket.WebSocketApp(
                    config['ws_url'],
                    on_message=on_message,
                    on_error=on_error,
                    on_close=on_close,
                    on_open=on_open
                )
                self.exchange_connections[connection_key] = ws
                logger.info(f"Starting WebSocket for {exchange.upper()} #{batch_id}...")
                ws.run_forever(ping_interval=30, ping_timeout=10)
            except Exception as e:
                logger.error(f"WebSocket error for {exchange.upper()} #{batch_id}: {e}")
        
        thread = threading.Thread(target=run_websocket, daemon=True)
        thread.start()
        self.exchange_threads[connection_key] = thread
    
    def _subscribe_to_all_symbols(self, exchange, symbols, batch_id=0):
        """Подписывается на все символы для биржи"""
        connection_key = f"{exchange}_{batch_id}"
        ws = self.exchange_connections.get(connection_key)
        if not ws:
            return
        
        symbols_to_subscribe = symbols
        
        if exchange == 'binance':
            subscribe_msg = {
                "method": "SUBSCRIBE",
                "params": [f"{symbol.lower()}@ticker" for symbol in symbols_to_subscribe],
                "id": 1
            }
            ws.send(json.dumps(subscribe_msg))
            
        elif exchange == 'mexc':
            for symbol in symbols_to_subscribe:
                ws_symbol = symbol if "_" in symbol else f"{symbol}_USDT"
                subscribe_ticker = {
                    "method": "sub.ticker",
                    "param": {
                        "symbol": ws_symbol
                    }
                }
                ws.send(json.dumps(subscribe_ticker))

                subscribe_deal = {
                    "method": "sub.deal",
                    "param": {
                        "symbol": ws_symbol
                    }
                }
                ws.send(json.dumps(subscribe_deal))
            
        elif exchange == 'bybit':
            for symbol in symbols_to_subscribe:
                try:
                    subscribe_msg = {
                        "op": "subscribe",
                        "args": [f"publicTrade.{symbol}"]
                    }
                    ws.send(json.dumps(subscribe_msg))
                    time.sleep(0.005)
                except Exception as e:
                    logger.error(f"Bybit send error for {symbol}: {e}")
            
        elif exchange == 'okx':
            subscribe_msg = {
                "op": "subscribe",
                "args": [{"channel": "tickers", "instId": symbol} for symbol in symbols_to_subscribe]
            }
            ws.send(json.dumps(subscribe_msg))
            
        elif exchange == 'bitget':
            subscribe_msg = {
                "op": "subscribe",
                "args": [{"instType": "USDT-FUTURES", "channel": "ticker", "instId": symbol} for symbol in symbols_to_subscribe]
            }
            ws.send(json.dumps(subscribe_msg))
        
        elif exchange == 'gate':
            subscribe_msg = {
                "time": int(time.time()),
                "channel": "futures.tickers",
                "event": "subscribe",
                "payload": symbols_to_subscribe
            }
            ws.send(json.dumps(subscribe_msg))
            request_msg = {
                "time": int(time.time()),
                "channel": "futures.tickers",
                "event": "req",
                "payload": symbols_to_subscribe,
            }
            ws.send(json.dumps(request_msg))
            
        elif exchange == 'bingx':
            # BingX требует отдельную подписку для каждого символа
            for i, symbol in enumerate(symbols_to_subscribe):
                subscribe_msg = {
                    "id": f"bingx_{i}",
                    "reqType": "sub",
                    "dataType": f"{symbol}@ticker"
                }
                ws.send(json.dumps(subscribe_msg))
                time.sleep(0.01)  # Небольшая задержка между подписками
            logger.info(f"Subscribed to {len(symbols_to_subscribe)} symbols on BingX")
        
        if exchange not in self.subscribed_symbols:
            self.subscribed_symbols[exchange] = set()
        self.subscribed_symbols[exchange].update(symbols_to_subscribe)
    
    def _handle_exchange_message(self, exchange, message):
        """Обрабатывает входящие сообщения от биржи"""
        # Игнорируем сообщения от невидимых бирж
        if not self.exchange_visibility.get(exchange, True):
            return
        
        try:
            # BingX отправляет данные в GZIP-сжатом виде
            if exchange == 'bingx':
                import gzip
                if isinstance(message, bytes):
                    try:
                        message = gzip.decompress(message).decode('utf-8')
                    except Exception:
                        return

            if isinstance(message, bytes):
                try:
                    message = message.decode('utf-8')
                except Exception:
                    return

            if isinstance(message, str):
                stripped = message.strip()
                if not stripped or stripped.lower() in {"ping", "pong"}:
                    return
                message = stripped

            try:
                data = json.loads(message)
            except json.JSONDecodeError:
                logger.debug("Non-JSON message from %s: %s", exchange, str(message)[:200])
                return
            
            if exchange == 'binance':
                self._handle_binance_message(data)
            elif exchange == 'mexc':
                self._handle_mexc_message(data)
            elif exchange == 'bybit':
                self._handle_bybit_message(data)
            elif exchange == 'okx':
                self._handle_okx_message(data)
            elif exchange == 'bitget':
                self._handle_bitget_message(data)
            elif exchange == 'gate':
                self._handle_gate_message(data)
            elif exchange == 'bingx':
                self._handle_bingx_message(data)
                
        except Exception as e:
            logger.error(f"Error handling message from {exchange}: {e}")
    
    def _handle_binance_message(self, data):
        """Обрабатывает сообщения от Binance"""
        try:
            if 'e' in data and data['e'] == '24hrTicker':
                symbol = data.get('s', '').upper()
                price = float(data.get('c', 0))
                
                if price > 0 and symbol:
                    # Используем маппинг для получения имени токена
                    token_name = self.binance_symbol_to_token.get(symbol)
                    if token_name:
                        self._update_token_price(token_name, 'binance', price)
        except Exception as e:
            logger.error(f"Binance error: {e}")
    
    def _handle_mexc_message(self, data):
        """Обрабатывает сообщения от MEXC"""
        try:
            if isinstance(data, dict):
                channel = data.get("channel", "")
                
                if channel == "push.ticker" and "data" in data:
                    ticker_data = data["data"]
                    symbol = ticker_data.get("symbol", "").replace("_USDT", "USDT")
                    
                    price = 0
                    if "lastPrice" in ticker_data:
                        price = float(ticker_data["lastPrice"])
                    elif "last" in ticker_data:
                        price = float(ticker_data["last"])
                    
                    if price > 0 and symbol:
                        # Используем маппинг для получения имени токена
                        token_name = self.mexc_symbol_to_token.get(symbol)
                        if token_name:
                            self._update_token_price(token_name, 'mexc', price)
                elif channel == "push.deal" and "data" in data:
                    deals = data["data"]
                    if isinstance(deals, list) and deals:
                        last_deal = deals[-1]
                        symbol = (last_deal.get("symbol") or last_deal.get("s") or "").replace("_USDT", "USDT")
                        raw_price = last_deal.get("price") or last_deal.get("p")
                        if raw_price is not None and symbol:
                            try:
                                price = float(raw_price)
                            except (TypeError, ValueError):
                                price = None
                            if price and price > 0:
                                token_name = self.mexc_symbol_to_token.get(symbol)
                                if token_name:
                                    self._update_token_price(token_name, 'mexc', price)
        except Exception as e:
            logger.error(f"MEXC error: {e}")
    
    def _handle_bybit_message(self, data):
        """Обрабатывает сообщения от Bybit"""
        try:
            if 'topic' in data and 'data' in data:
                topic = data['topic']
                trade_data = data['data']
                
                if 'publicTrade' in topic:
                    if isinstance(trade_data, list) and len(trade_data) > 0:
                        last_trade = trade_data[-1]
                        price = float(last_trade.get('p', 0))
                        symbol = last_trade.get('s', '')
                        
                        if price > 0 and symbol:
                            # Используем маппинг для получения имени токена
                            token_name = self.bybit_symbol_to_token.get(symbol)
                            if token_name:
                                self._update_token_price(token_name, 'bybit', price)
        except Exception as e:
            logger.error(f"Bybit error: {e}")
    
    def _handle_okx_message(self, data):
        """Обрабатывает сообщения от OKX"""
        try:
            if 'data' in data:
                ticker_data = data['data'][0] if isinstance(data['data'], list) else data['data']
                symbol = ticker_data.get('instId', '')
                
                price = float(ticker_data.get('last', 0))
                
                if price > 0 and symbol:
                    # Используем маппинг для получения имени токена
                    token_name = self.okx_symbol_to_token.get(symbol)
                    if token_name:
                        self._update_token_price(token_name, 'okx', price)
        except Exception as e:
            logger.error(f"OKX error: {e}")
    
    def _handle_bitget_message(self, data):
        """Обрабатывает сообщения от Bitget"""
        try:
            if 'data' in data:
                ticker_list = data['data']
                
                if isinstance(ticker_list, list):
                    for ticker_data in ticker_list:
                        symbol = ticker_data.get('instId', '')
                        price = float(ticker_data.get('last', 0)) or float(ticker_data.get('lastPr', 0))
                        
                        if price > 0 and symbol:
                            # Используем маппинг для получения имени токена
                            token_name = self.bitget_symbol_to_token.get(symbol)
                            if token_name:
                                self._update_token_price(token_name, 'bitget', price)
                else:
                    symbol = ticker_list.get('instId', '')
                    price = float(ticker_list.get('last', 0))
                    
                    if price > 0 and symbol:
                        # Используем маппинг для получения имени токена
                        token_name = self.bitget_symbol_to_token.get(symbol)
                        if token_name:
                            self._update_token_price(token_name, 'bitget', price)
        except Exception as e:
            logger.error(f"Bitget error: {e}")
    
    def _handle_gate_message(self, data):
        """Обрабатывает сообщения от Gate.io"""
        try:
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
                symbol = ticker.get('contract') or ticker.get('symbol')
                price_str = ticker.get('last') or ticker.get('last_price')
                if symbol and price_str:
                    try:
                        price = float(price_str)
                    except (TypeError, ValueError):
                        continue
                    if price > 0:
                        token_name = self.gate_symbol_to_token.get(symbol.upper())
                        if token_name:
                            self._update_token_price(token_name, 'gate', price)
        except Exception as e:
            logger.error(f"Gate error: {e}")

    def _handle_bingx_message(self, data):
        """Обрабатывает сообщения от BingX"""
        try:
            # Игнорируем подтверждения подписки
            if data.get('code') == 0 and 'dataType' in data:
                dataType = data.get('dataType', '')
                
                # Обрабатываем только ticker данные
                if '@ticker' in dataType and 'data' in data:
                    ticker_data = data['data']
                    
                    if isinstance(ticker_data, dict):
                        # Символ в поле 's' (например "BTC-USDT")
                        symbol = ticker_data.get('s', '')
                        # Последняя цена в поле 'c' (close price)
                        price_str = ticker_data.get('c', '')
                        
                        if price_str and symbol:
                            try:
                                price = float(price_str)
                                if price > 0:
                                    # Используем маппинг для получения имени токена
                                    token_name = self.bingx_symbol_to_token.get(symbol)
                                    if token_name:
                                        self._update_token_price(token_name, 'bingx', price)
                            except (ValueError, TypeError):
                                pass
        except Exception as e:
            logger.error(f"BingX error: {e}")
    
    def _update_token_price(self, token_name, exchange, price):
        """
        ОПТИМИЗИРОВАННОЕ обновление цены токена
        
        Args:
            token_name: имя токена (например, 'BTC', 'ETH')
            exchange: биржа ('binance', 'mexc', 'bybit', 'okx', 'bitget')
            price: цена токена
        
        Обрабатывает только реальные изменения цен, игнорируя дублирующие тики.
        Это снижает нагрузку в 5-10 раз!
        """
        # Игнорируем обновления от невидимых бирж (первая проверка для экономии ресурсов)
        if not self.exchange_visibility.get(exchange, True):
            return
        
        # Пропускаем токены из черного списка
        if self.is_blacklisted(token_name):
            return
        
        if token_name not in self.price_data:
            self.price_data[token_name] = {
                'mexc': None, 'binance': None, 'bybit': None,
                'okx': None, 'bitget': None, 'gate': None, 'bingx': None, 'dex': None,
                'last_update': time.time()
            }
        
        old_price = self.price_data[token_name].get(exchange)
        
        # Важно фиксировать каждый тик даже при одинаковой цене
        price_changed = old_price != price
        
        # Цена изменилась - обновляем всё
        self.price_data[token_name][exchange] = price
        self.price_data[token_name]['last_update'] = time.time()
        
        history_kwargs = {f"{exchange}_price": price}
        self.update_history(token_name, **history_kwargs)
        
        if price_changed:
            self._check_spreads_for_token(token_name, updated_exchange=exchange)
        
        try:
            self.gui_queue.put_nowait({
                'type': 'price_update',
                'token_name': token_name,
                'exchange': exchange,
                'price': price
            })
        except queue.Full:
            try:
                self.gui_queue.get_nowait()
            except queue.Empty:
                pass

        try:
            if hasattr(self.parent_gui, "forward_chart_tick"):
                self.parent_gui.forward_chart_tick(token_name, exchange, price, time.time())
        except Exception as exc:
            logger.debug("Chart stream forward failed for %s: %s", token_name, exc)

        try:
            if hasattr(self.parent_gui, "notify_chart_update"):
                self.parent_gui.notify_chart_update(token_name)
        except Exception as exc:
            logger.debug("Chart update notification failed for %s: %s", token_name, exc)
    
    def _check_spreads_for_token(self, token_name, updated_exchange=None):
        """
        ОПТИМИЗИРОВАННАЯ проверка спредов для токена
        
        Args:
            token_name: имя токена
            updated_exchange: биржа которая обновилась (для оптимизации)
        
        Если updated_exchange указана, проверяем только пары с этой биржей.
        Это снижает нагрузку в ~3 раза (5 проверок вместо 15).
        """
        # Пропускаем токены из черного списка
        if self.is_blacklisted(token_name):
            return
        
        if token_name not in self.price_data:
            return
        
        prices = self.price_data[token_name]
        available_prices = {ex: price for ex, price in prices.items() 
                          if price is not None and ex != 'last_update'}
        
        # ОПТИМИЗАЦИЯ: если известна обновившаяся биржа, проверяем только её пары
        if updated_exchange and updated_exchange in available_prices:
            updated_price = available_prices[updated_exchange]
            
            # Проверяем только пары где участвует обновившаяся биржа
            for other_exchange, other_price in available_prices.items():
                if other_exchange == updated_exchange:
                    continue  # Не сравниваем биржу саму с собой
                
                if updated_price and other_price:
                    spread = ((other_price - updated_price) / updated_price) * 100
                    abs_spread = abs(spread)
                    
                    if abs_spread >= self.spread_threshold:
                        self.check_spread_immediately(token_name, updated_price, other_price, 
                                                     updated_exchange, other_exchange)
        else:
            # Fallback: если updated_exchange не указана, проверяем все пары (как раньше)
            exchanges = list(available_prices.keys())
            for i in range(len(exchanges)):
                for j in range(i + 1, len(exchanges)):
                    ex1, ex2 = exchanges[i], exchanges[j]
                    price1, price2 = available_prices[ex1], available_prices[ex2]
                    
                    if price1 and price2:
                        spread = ((price2 - price1) / price1) * 100
                        abs_spread = abs(spread)
                        
                        if abs_spread >= self.spread_threshold:
                            self.check_spread_immediately(token_name, price1, price2, ex1, ex2)



