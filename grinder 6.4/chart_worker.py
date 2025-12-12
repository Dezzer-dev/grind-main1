"""Standalone PyQtGraph-based chart renderer.

The worker expects a stream of JSON messages (newline separated) on stdin by default.
Each message should have the form:

    {
        "token": "BTC",
        "timestamp": 1730900000.123,   # seconds since epoch
        "prices": {
            "mexc": 0.12345,
            "binance": 0.12340,
            ...
        }
    }

Messages can cover multiple tokens; the worker filters by the token requested via
command-line flag. Use the --demo switch to run a synthetic feed without external input.

This process is designed to be spawned from the main Tk GUI via subprocess or
`multiprocessing.Process`. Communication can be swapped to another transport by
replacing `StdInJsonStream` with an implementation that pulls from a socket or
`multiprocessing.Pipe`.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import queue
import random
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, Optional
from datetime import datetime


def _try_import_qt():
    try:
        from PyQt5 import QtCore, QtGui, QtWidgets  # type: ignore
    except ModuleNotFoundError as exc_pyqt5:
        try:
            from PySide6 import QtCore, QtWidgets, QtGui  # type: ignore
        except ModuleNotFoundError as exc_pyside6:  # pragma: no cover - env specific
            raise RuntimeError(
                "Neither PyQt5 nor PySide6 is installed. Install one of them to use chart_worker."
            ) from exc_pyside6
    return QtCore, QtGui, QtWidgets


def _try_import_pyqtgraph():
    try:
        import pyqtgraph as pg  # type: ignore
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "pyqtgraph is not installed. Run 'pip install pyqtgraph' before using chart_worker."
        ) from exc
    return pg


QtCore, QtGui, QtWidgets = _try_import_qt()
pg = _try_import_pyqtgraph()
pg.setConfigOptions(antialias=True)
from pyqtgraph.graphicsItems.DateAxisItem import DateAxisItem  # type: ignore
Signal = getattr(QtCore, "Signal", getattr(QtCore, "pyqtSignal"))


@dataclass
class PriceSnapshot:
    timestamp: float
    prices: Dict[str, float]


class StdInJsonStream:
    """Reads newline-delimited JSON messages from stdin in a background thread."""

    def __init__(self, token_filter: Optional[str] = None):
        self._queue: queue.Queue[PriceSnapshot] = queue.Queue(maxsize=10_000)
        self._stop_event = threading.Event()
        self._thread = threading.Thread(
            target=self._reader, args=(token_filter,), name="stdin-json-stream", daemon=True
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._thread.join(timeout=1.0)

    def get_snapshot(self, timeout: float = 0.0) -> Optional[PriceSnapshot]:
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def _reader(self, token_filter: Optional[str]) -> None:
        stream = sys.stdin
        while not self._stop_event.is_set():
            line = stream.readline()
            if not line:
                time.sleep(0.05)
                continue
            line = line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue

            token = payload.get("token")
            if token_filter and token != token_filter:
                continue

            ts = payload.get("timestamp")
            prices = payload.get("prices")
            if not isinstance(ts, (int, float)) or not isinstance(prices, dict):
                continue

            snapshot = PriceSnapshot(timestamp=float(ts), prices=_sanitize_prices(prices))
            try:
                self._queue.put(snapshot, timeout=0.1)
            except queue.Full:
                # Drop oldest if queue saturated
                try:
                    _ = self._queue.get_nowait()
                except queue.Empty:
                    pass
                try:
                    self._queue.put_nowait(snapshot)
                except queue.Full:
                    pass  # give up


def _sanitize_prices(prices: Dict[str, object]) -> Dict[str, float]:
    sanitized: Dict[str, float] = {}
    for exchange, value in prices.items():
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            continue
        sanitized[str(exchange)] = numeric
    return sanitized


class DemoFeed(threading.Thread):
    """Synthetic price generator used for local testing."""

    def __init__(self, target: Callable[[PriceSnapshot], None], token: str, interval: float = 0.1):
        super().__init__(name="demo-feed", daemon=True)
        self._target = target
        self._token = token
        self._interval = interval
        self._counter = 0
        self._running = threading.Event()
        self._running.set()

    def run(self) -> None:
        base_price = 23000.0
        while self._running.is_set():
            now_ts = time.time()
            phase = now_ts / 3.0

            mexc_price = base_price + math.sin(phase) * 120 + (random.random() - 0.5) * 25
            binance_price = base_price + math.cos(phase / 1.5) * 100 + (random.random() - 0.5) * 20
            okx_price = base_price + math.sin(phase / 2.3) * 80 + (random.random() - 0.5) * 18
            dex_price = base_price + math.sin(phase / 4.0) * 160 + (random.random() - 0.5) * 30
            bybit_price = base_price + math.cos(phase / 2.0) * 70 + (random.random() - 0.5) * 15
            bitget_price = base_price + math.sin(phase / 1.3) * 60 + (random.random() - 0.5) * 12
            gate_price = base_price + math.cos(phase / 1.8) * 55 + (random.random() - 0.5) * 10
            bingx_price = base_price + math.sin(phase / 1.1) * 45 + (random.random() - 0.5) * 9

            snapshot = PriceSnapshot(
                timestamp=now_ts,
                prices={
                    "mexc": mexc_price,
                    "binance": binance_price,
                    "okx": okx_price,
                    "dex": dex_price,
                    "bybit": bybit_price,
                    "bitget": bitget_price,
                    "gate": gate_price,
                    "bingx": bingx_price,
                },
            )
            self._target(snapshot)
            self._counter += 1
            time.sleep(self._interval)

    def stop(self) -> None:
        self._running.clear()


class PriceCurve:
    """Maintains historical price data for one exchange."""

    def __init__(self, name: str, pen: pg.mkPen, max_points: int = 6000):
        self.name = name
        self.pen = pen
        self.max_points = max_points
        self.curve = pg.PlotDataItem(
            pen=self.pen,
            name=self.name,
            connect="finite",
            antialias=True,
        )
        self.timestamps: list[float] = []
        self.values: list[float] = []

    def append(self, timestamp: float, value: float) -> None:
        if self.timestamps:
            last_ts = self.timestamps[-1]
            if timestamp < last_ts:
                # Drop out-of-order samples to prevent pyqtgraph from drawing
                # long diagonal connectors across the chart.
                return
            if timestamp == last_ts:
                # Replace the latest point rather than duplicating the timestamp.
                self.values[-1] = value
                self.curve.setData(self.timestamps, self.values)
                return
        self.timestamps.append(timestamp)
        self.values.append(value)
        if len(self.timestamps) > self.max_points:
            excess = len(self.timestamps) - self.max_points
            del self.timestamps[:excess]
            del self.values[:excess]
        self.curve.setData(self.timestamps, self.values)

    def clear(self) -> None:
        self.timestamps.clear()
        self.values.clear()
        self.curve.clear()


class TokenChart(QtWidgets.QMainWindow):
    """PyQtGraph window that renders multiple exchange prices for a single token."""
    COLOR_MAP = {
        "mexc": (0, 255, 0),
        "binance": (255, 215, 0),
        "bybit": (0, 128, 255),
        "okx": (255, 255, 255),
        "bitget": (64, 224, 208),
        "gate": (255, 127, 80),
        "bingx": (255, 0, 255),
        "dex": (255, 0, 0),
    }

    def __init__(self, token: str, window_seconds: float = 120.0, demo: bool = False, always_on_top: bool = False):
        super().__init__()
        self.token = token
        self.window_seconds = window_seconds
        self.demo = demo
        self.always_on_top = always_on_top
        
        # Устанавливаем флаг "поверх всех окон" ДО создания виджетов
        if always_on_top:
            self.setWindowFlags(self.windowFlags() | QtCore.Qt.WindowStaysOnTopHint)
        
        self.setWindowTitle(f"PyQtGraph Hybrid Chart — {self.token}")
        self.resize(1100, 650)

        self._plot_widget = pg.PlotWidget(
            background="black",
            axisItems={"bottom": DateAxisItem()},
        )
        self._plot_widget.showGrid(x=True, y=True, alpha=0.3)
        self._plot_widget.setLabel("left", "Price")
        self._plot_widget.setLabel("bottom", "Time")
        self._plot_widget.setContentsMargins(18, 42, 12, 10)
        # Заголовок не устанавливаем, чтобы убрать плашку "LIVE MODE — last update"
        # self._plot_widget.setTitle(f"{mode_title} — waiting for updates", color="#AAAAAA")
        self.setCentralWidget(self._plot_widget)

        self._curves: Dict[str, PriceCurve] = {}
        self.price_labels: Dict[str, pg.TextItem] = {}
        self.price_lines: Dict[str, pg.InfiniteLine] = {}
        for exchange, rgb in self.COLOR_MAP.items():
            pen = pg.mkPen(color=rgb, width=2)
            curve = PriceCurve(name=exchange.upper(), pen=pen)
            self._curves[exchange] = curve
            self._plot_widget.addItem(curve.curve)

            color = QtGui.QColor(*rgb)
            label = pg.TextItem(color=color, anchor=(0.5, 0.5))  # anchor по центру
            label.setVisible(False)
            self.price_labels[exchange] = label
            self._plot_widget.addItem(label)

            line_pen = pg.mkPen(color=rgb, width=1, style=QtCore.Qt.DashLine)
            line = pg.InfiniteLine(angle=0, pen=line_pen)
            line.setVisible(False)
            self.price_lines[exchange] = line
            self._plot_widget.addItem(line)

        self.spread_text_items = []
        # Создаем достаточно элементов для всех возможных пар спредов
        # Для 8 бирж может быть до C(8,2) = 28 пар, создаем 30 для запаса
        max_spread_items = 30
        for _ in range(max_spread_items):
            item = pg.TextItem(color="#CCCCCC", anchor=(0, 1))
            item.setVisible(False)
            self._plot_widget.addItem(item)
            self.spread_text_items.append(item)

        self._last_timestamp = 0.0
        self._y_range_padding = 0.015
        self._history_snapshots: deque[PriceSnapshot] = deque(maxlen=4000)
        self._spread_window: Optional["SpreadWindow"] = None
        scene = self._plot_widget.scene()
        if scene is not None:
            scene.sigMouseClicked.connect(self._handle_mouse_click)

    def consume_snapshot(self, snapshot: PriceSnapshot) -> None:
        self._history_snapshots.append(snapshot)
        self._last_timestamp = snapshot.timestamp
        timestamp = snapshot.timestamp
        prices = snapshot.prices
        for exchange, value in prices.items():
            curve = self._curves.get(exchange.lower())
            if not curve:
                continue
            curve.append(timestamp, value)
        self._update_view(timestamp, prices)
        self._notify_spread_window(snapshot)

    def _update_view(self, timestamp: float, prices: Dict[str, float]) -> None:
        left = timestamp - self.window_seconds
        if left < 0:
            left = 0.0
        right = timestamp if timestamp > left else left + self.window_seconds
        self._plot_widget.setXRange(left, right, padding=0.0)

        y_min = None
        y_max = None
        for curve in self._curves.values():
            if not curve.values:
                continue
            recent = curve.values[-600:]
            local_min = min(recent)
            local_max = max(recent)
            y_min = local_min if y_min is None else min(y_min, local_min)
            y_max = local_max if y_max is None else max(y_max, local_max)

        if y_min is not None and y_max is not None:
            if y_max == y_min:
                padding = max(abs(y_min), 1.0) * self._y_range_padding
            else:
                padding = (y_max - y_min) * self._y_range_padding
            self._plot_widget.setYRange(y_min - padding, y_max + padding, padding=0.0)

        self._update_price_annotations(prices)
        self._update_spread_panel(prices)

    def _update_price_annotations(self, prices: Dict[str, float]) -> None:
        try:
            (x_left, x_right), (y_bottom, y_top) = self._plot_widget.viewRange()
        except Exception:
            return

        x_span = x_right - x_left
        if not math.isfinite(x_span) or x_span == 0:
            x_span = 1.0
        # Позиция меток в центре графика
        label_x = (x_left + x_right) / 2.0

        for exchange, label in self.price_labels.items():
            line = self.price_lines.get(exchange)
            price = prices.get(exchange)
            if price is None:
                label.setVisible(False)
                if line:
                    line.setVisible(False)
                continue

            label.setText(f"{exchange.upper()} {price:.6f}")
            label.setPos(label_x, price)
            label.setVisible(True)
            if line:
                line.setPos(price)
                line.setVisible(True)

    def _update_spread_panel(self, prices: Dict[str, float]) -> None:
        entries = []
        exchanges = [ex for ex in self.COLOR_MAP.keys() if ex in prices]
        for i in range(len(exchanges)):
            for j in range(i + 1, len(exchanges)):
                ex1 = exchanges[i]
                ex2 = exchanges[j]
                p1 = prices.get(ex1)
                p2 = prices.get(ex2)
                if p1 is None or p2 is None or not math.isfinite(p1) or p1 == 0:
                    continue
                spread = ((p2 - p1) / p1) * 100
                entries.append((abs(spread), spread, ex1, ex2))

        entries.sort(key=lambda item: item[0], reverse=True)

        try:
            (x_left, x_right), (y_bottom, y_top) = self._plot_widget.viewRange()
        except Exception:
            return

        x_span = x_right - x_left
        y_span = y_top - y_bottom
        if not math.isfinite(x_span) or x_span == 0:
            x_span = 1.0
        if not math.isfinite(y_span) or y_span == 0:
            y_span = 1.0

        base_x = x_left + x_span * 0.02
        # Динамический интервал между элементами в зависимости от количества
        # Если элементов много, уменьшаем интервал, чтобы все поместились
        num_entries = len(entries)
        if num_entries > 0:
            # Используем до 75% высоты графика для спредов (было 80%, уменьшили для отступа сверху)
            max_spread_height = y_span * 0.75
            spacing = max_spread_height / max(num_entries, 1)
            # Минимальный интервал 0.02, максимальный 0.05
            spacing = max(0.02, min(0.05, spacing))
        else:
            spacing = 0.05
        
        # Добавляем отступ сверху, чтобы спреды не вылезали за верхний край
        # Отступ составляет 5% от высоты графика
        top_offset = y_span * 0.05
        start_y = y_top - top_offset
        
        for index, item in enumerate(self.spread_text_items):
            if index < len(entries):
                _, spread_value, ex1, ex2 = entries[index]
                text = f"{ex1.upper()} vs {ex2.upper()}: {spread_value:+.2f}%"
                item.setText(text)
                color = QtGui.QColor(*self.COLOR_MAP.get(ex1, (200, 200, 200)))
                item.setColor(color)
                # Позиционируем с учетом отступа сверху
                y_pos = start_y - index * y_span * spacing
                item.setPos(base_x, y_pos)
                item.setVisible(True)
            else:
                item.setVisible(False)

    def _handle_mouse_click(self, event) -> None:
        try:
            if event.button() != QtCore.Qt.LeftButton:
                return
        except Exception:
            return

        if not getattr(event, "double", lambda: False)():
            return

        try:
            view_pos = self._plot_widget.getPlotItem().vb.mapSceneToView(event.scenePos())
        except Exception:
            return

        if self._is_within_spread_panel(view_pos):
            self._open_spread_window()
            event.accept()

    def _is_within_spread_panel(self, view_pos: QtCore.QPointF) -> bool:
        try:
            (x_left, x_right), (y_bottom, y_top) = self._plot_widget.viewRange()
        except Exception:
            return False

        span_x = x_right - x_left
        span_y = y_top - y_bottom
        if span_x <= 0 or span_y <= 0:
            return False

        threshold_x = x_left + span_x * 0.35
        threshold_y = y_top - span_y * 0.35
        return view_pos.x() <= threshold_x and view_pos.y() >= threshold_y

    def _open_spread_window(self) -> None:
        if self._spread_window and not self._spread_window.isHidden():
            self._spread_window.raise_()
            self._spread_window.activateWindow()
            return

        pairs = self._build_spread_pairs()
        if not pairs:
            QtWidgets.QMessageBox.information(
                self,
                "Spread History",
                "Недостаточно данных для построения спредов.",
            )
            return

        # Получаем флаг always_on_top из родительского окна (если есть)
        always_on_top = getattr(self, '_always_on_top', False)
        window = SpreadWindow(self, pairs, always_on_top=always_on_top)
        window.bootstrap(list(self._history_snapshots))
        window.closed.connect(self._handle_spread_window_closed)
        self._spread_window = window
        window.show()
        # Применяем флаг после показа окна (на случай если PyQt сбросил его)
        if always_on_top:
            window.setWindowFlags(window.windowFlags() | QtCore.Qt.WindowStaysOnTopHint)
            window.show()

    def _handle_spread_window_closed(self) -> None:
        self._spread_window = None

    def _build_spread_pairs(self) -> list[tuple[str, str]]:
        available = []
        for name, curve in self._curves.items():
            if curve.values:
                available.append(name)

        if not available:
            return []

        pairs: list[tuple[str, str]] = []
        # Добавляем все пары DEX с другими биржами (приоритетные)
        if "dex" in available:
            for exchange in available:
                if exchange != "dex":
                    pairs.append((exchange, "dex"))

        # Добавляем приоритетные пары между CEX биржами
        priority_pairs = [
            ("mexc", "binance"),
            ("mexc", "bybit"),
            ("binance", "okx"),
            ("binance", "bybit"),
            ("okx", "bybit"),
            ("mexc", "okx"),
            ("mexc", "bitget"),
            ("mexc", "gate"),
            ("mexc", "bingx"),
            ("binance", "bitget"),
            ("binance", "gate"),
            ("binance", "bingx"),
            ("bybit", "okx"),
            ("bybit", "bitget"),
            ("bybit", "gate"),
            ("bybit", "bingx"),
            ("okx", "bitget"),
            ("okx", "gate"),
            ("okx", "bingx"),
            ("bitget", "gate"),
            ("bitget", "bingx"),
            ("gate", "bingx"),
        ]
        for pair in priority_pairs:
            if pair[0] in available and pair[1] in available and pair not in pairs:
                pairs.append(pair)

        # Добавляем все остальные возможные пары
        for i in range(len(available)):
            for j in range(i + 1, len(available)):
                candidate = (available[i], available[j])
                if candidate not in pairs:
                    pairs.append(candidate)

        # Возвращаем ВСЕ пары, без ограничений
        return pairs

    def _notify_spread_window(self, snapshot: PriceSnapshot) -> None:
        if self._spread_window is not None:
            self._spread_window.append_snapshot(snapshot)


class SpreadWindow(QtWidgets.QMainWindow):
    closed = Signal()

    @staticmethod
    def _get_pair_color(pair: tuple[str, str], color_map: Dict[str, tuple[int, int, int]], pair_index: int = 0) -> tuple[int, int, int]:
        """
        Генерирует уникальный цвет для пары спредов путем смешивания цветов двух бирж.
        Это гарантирует, что каждая пара будет иметь уникальный цвет.
        Использует нормализованное смешивание и дополнительную вариацию для различимости.
        """
        ex1, ex2 = pair
        color1 = color_map.get(ex1, (200, 200, 200))
        color2 = color_map.get(ex2, (200, 200, 200))
        
        # Нормализуем цвета для более равномерного смешивания
        # Конвертируем в float для точности
        r1, g1, b1 = color1[0] / 255.0, color1[1] / 255.0, color1[2] / 255.0
        r2, g2, b2 = color2[0] / 255.0, color2[1] / 255.0, color2[2] / 255.0
        
        # Создаем хэш из названий бирж для дополнительной вариации
        # Это гарантирует, что одинаковые комбинации бирж всегда дают одинаковый цвет
        pair_hash = hash(f"{ex1}_{ex2}") % 1000
        hash_variation = (pair_hash % 100) / 500.0  # Вариация от -0.1 до 0.1
        
        # Смешиваем с разными весами для разных каналов
        # Добавляем небольшую вариацию на основе хэша для уникальности
        base_weight1 = 0.55
        base_weight2 = 0.45
        
        # Применяем вариацию к весам для создания большего разнообразия
        weight1_r = base_weight1 + hash_variation * 0.1
        weight2_r = base_weight2 - hash_variation * 0.1
        weight1_g = base_weight1 - hash_variation * 0.05
        weight2_g = base_weight2 + hash_variation * 0.05
        weight1_b = base_weight1 + hash_variation * 0.15
        weight2_b = base_weight2 - hash_variation * 0.15
        
        r = (r1 * weight1_r + r2 * weight2_r)
        g = (g1 * weight1_g + g2 * weight2_g)
        b = (b1 * weight1_b + b2 * weight2_b)
        
        # Применяем небольшую коррекцию для увеличения контраста
        # Увеличиваем яркость смешанного цвета для лучшей видимости
        brightness_boost = 1.15
        r = min(1.0, r * brightness_boost)
        g = min(1.0, g * brightness_boost)
        b = min(1.0, b * brightness_boost)
        
        # Гарантируем минимальную яркость для видимости на темном фоне
        min_brightness = 0.3
        current_brightness = (r + g + b) / 3.0
        if current_brightness < min_brightness:
            boost_factor = min_brightness / current_brightness
            r = min(1.0, r * boost_factor)
            g = min(1.0, g * boost_factor)
            b = min(1.0, b * boost_factor)
        
        # Конвертируем обратно в 0-255 и ограничиваем значения
        r = max(0, min(255, int(r * 255)))
        g = max(0, min(255, int(g * 255)))
        b = max(0, min(255, int(b * 255)))
        
        return (r, g, b)

    def __init__(self, parent_chart: TokenChart, pairs: Iterable[tuple[str, str]], always_on_top: bool = False):
        super().__init__(parent_chart)
        self._parent_chart = parent_chart
        self._pairs = list(dict.fromkeys(pairs))
        self.always_on_top = always_on_top
        
        # Устанавливаем флаг "поверх всех окон" ДО создания виджетов
        if always_on_top:
            self.setWindowFlags(self.windowFlags() | QtCore.Qt.WindowStaysOnTopHint)
        
        self.setWindowTitle(f"Spread History — {parent_chart.token}")
        # Увеличиваем размер окна для отображения большего количества спредов
        # Высота зависит от количества пар (минимум 480, но больше если пар много)
        num_pairs = len(self._pairs)
        window_height = max(480, min(900, 400 + num_pairs * 25))  # ~25px на каждую пару
        self.resize(800, window_height)

        self._plot_widget = pg.PlotWidget(
            background="black",
            axisItems={"bottom": DateAxisItem()},
        )
        self._plot_widget.showGrid(x=True, y=True, alpha=0.3)
        self._plot_widget.setLabel("left", "Spread %")
        self._plot_widget.setLabel("bottom", "Time")
        self._plot_widget.setContentsMargins(14, 36, 12, 12)
        self._plot_widget.enableAutoRange(axis="y", enable=True)
        self.setCentralWidget(self._plot_widget)
        # Легенда не добавляется, так как метки спредов с названиями бирж отображаются на графике
        
        # Подключаем обработчик изменения диапазона для обновления меток при масштабировании/прокрутке
        self._plot_widget.getPlotItem().getViewBox().sigRangeChanged.connect(self._on_view_range_changed)

        zero_pen = pg.mkPen(color=(100, 100, 100), width=1, style=QtCore.Qt.DashLine)
        self._zero_line = pg.InfiniteLine(angle=0, pen=zero_pen)
        self._plot_widget.addItem(self._zero_line)

        self._max_points = 2400
        self._timestamps: deque[float] = deque(maxlen=self._max_points)
        self._series: Dict[tuple[str, str], deque[float]] = {
            pair: deque(maxlen=self._max_points) for pair in self._pairs
        }
        self._curves: Dict[tuple[str, str], pg.PlotDataItem] = {}
        self._spread_labels: Dict[tuple[str, str], pg.TextItem] = {}
        self._spread_lines: Dict[tuple[str, str], pg.InfiniteLine] = {}
        for idx, pair in enumerate(self._pairs):
            # Используем уникальный цвет для каждой пары спредов
            # Передаем индекс для дополнительной вариации (хотя теперь используется хэш)
            color = self._get_pair_color(pair, parent_chart.COLOR_MAP, idx)
            color_qcolor = QtGui.QColor(*color)
            pen = pg.mkPen(color=color, width=2)
            curve = pg.PlotDataItem(
                pen=pen,
                name=f"{pair[0].upper()}-{pair[1].upper()}",
                connect="finite",
            )
            self._plot_widget.addItem(curve)
            self._curves[pair] = curve
            
            # Создаем текстовую метку для текущего значения спреда
            label = pg.TextItem(color=color_qcolor, anchor=(0.5, 0.5))  # anchor по центру
            label.setVisible(False)
            self._spread_labels[pair] = label
            self._plot_widget.addItem(label)
            
            # Создаем горизонтальную пунктирную линию для текущего значения спреда
            line_pen = pg.mkPen(color=color, width=1, style=QtCore.Qt.DashLine)
            line = pg.InfiniteLine(angle=0, pen=line_pen)
            line.setVisible(False)
            self._spread_lines[pair] = line
            self._plot_widget.addItem(line)

    def bootstrap(self, history: Iterable[PriceSnapshot]) -> None:
        snapshots = list(history)
        if len(snapshots) > self._max_points:
            snapshots = snapshots[-self._max_points :]
        for snapshot in snapshots:
            self.append_snapshot(snapshot, refresh=False)
        self._refresh_plot()

    def append_snapshot(self, snapshot: PriceSnapshot, refresh: bool = True) -> None:
        timestamp = getattr(snapshot, "timestamp", None)
        if not isinstance(timestamp, (int, float)):
            return

        self._timestamps.append(float(timestamp))
        prices = getattr(snapshot, "prices", {})
        if not isinstance(prices, dict):
            prices = {}

        for pair in self._pairs:
            spread_value = self._calculate_spread(prices, pair)
            self._series[pair].append(spread_value)

        if refresh:
            self._refresh_plot()

    def _refresh_plot(self) -> None:
        if not self._timestamps:
            return

        timestamps = list(self._timestamps)
        last_ts = timestamps[-1]

        # Обновляем данные кривых
        for pair, curve in self._curves.items():
            values = list(self._series[pair])
            curve.setData(timestamps, values)

        # Обновляем ценовые метки и линии для спредов
        self._update_spread_annotations()

        if last_ts > 0:
            left = last_ts - self._parent_chart.window_seconds
            if left < 0:
                left = 0.0
            self._plot_widget.setXRange(left, last_ts, padding=0.0)

    def _on_view_range_changed(self) -> None:
        """Обработчик изменения видимого диапазона графика"""
        # Обновляем метки при изменении масштаба или прокрутке
        self._update_spread_annotations()

    def _update_spread_annotations(self) -> None:
        """Обновление ценовых меток и горизонтальных линий для спредов"""
        try:
            (x_left, x_right), (y_bottom, y_top) = self._plot_widget.viewRange()
        except Exception:
            return

        x_span = x_right - x_left
        if not math.isfinite(x_span) or x_span == 0:
            x_span = 1.0
        
        # Позиция меток в центре графика
        label_x = (x_left + x_right) / 2.0

        # Собираем все пары с валидными значениями
        valid_pairs = []
        for pair in self._pairs:
            label = self._spread_labels.get(pair)
            line = self._spread_lines.get(pair)
            
            if not label or not line:
                continue

            # Получаем последнее значение спреда
            values = list(self._series[pair])
            if not values:
                label.setVisible(False)
                line.setVisible(False)
                continue

            last_value = values[-1]
            
            # Проверяем, что значение валидно и находится в видимом диапазоне
            if not math.isfinite(last_value) or math.isnan(last_value):
                label.setVisible(False)
                line.setVisible(False)
                continue
            
            # Проверяем, находится ли значение в видимом диапазоне Y
            if last_value < y_bottom or last_value > y_top:
                label.setVisible(False)
                line.setVisible(False)
                continue
            
            valid_pairs.append((pair, last_value, label, line))
        
        # Обновляем метки и линии для валидных пар
        for pair, last_value, label, line in valid_pairs:
            # Обновляем текст метки с названиями бирж и процентом спреда
            ex1, ex2 = pair
            label_text = f"{ex1.upper()}-{ex2.upper()} {last_value:+.2f}%"
            label.setText(label_text)
            label.setPos(label_x, last_value)
            label.setVisible(True)
            
            # Обновляем позицию горизонтальной пунктирной линии
            line.setPos(last_value)
            line.setVisible(True)

    @staticmethod
    def _calculate_spread(prices: Dict[str, float], pair: tuple[str, str]) -> float:
        ex1, ex2 = pair
        price1 = prices.get(ex1)
        price2 = prices.get(ex2)
        if price1 is None or price2 is None:
            return float("nan")
        try:
            p1 = float(price1)
            p2 = float(price2)
        except (TypeError, ValueError):
            return float("nan")
        if not math.isfinite(p1) or not math.isfinite(p2) or p1 == 0:
            return float("nan")
        return ((p2 - p1) / p1) * 100.0

    def closeEvent(self, event) -> None:
        try:
            self.closed.emit()
        finally:
            super().closeEvent(event)


class ChartController(QtCore.QObject):
    """Orchestrates data stream and updates the TokenChart on the Qt thread."""

    data_signal = Signal(object)

    def __init__(self, token: str, stream: StdInJsonStream | None = None, demo: bool = False, always_on_top: bool = False):
        super().__init__()
        self.demo = demo
        self.chart = TokenChart(token, demo=demo, always_on_top=always_on_top)
        # Сохраняем флаг для передачи в SpreadWindow
        self.chart._always_on_top = always_on_top
        self.chart.show()
        # Применяем флаг после показа окна (на случай если PyQt сбросил его)
        if always_on_top:
            self.chart.setWindowFlags(self.chart.windowFlags() | QtCore.Qt.WindowStaysOnTopHint)
            self.chart.show()

        self.stream = stream
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._poll)
        self.data_signal.connect(self.chart.consume_snapshot)

        self._demo_feed: Optional[DemoFeed] = None
        if self.demo:
            self._demo_feed = DemoFeed(self._submit_demo_snapshot, token=token)

    def start(self) -> None:
        if self.stream:
            self.stream.start()
        if self._demo_feed:
            self._demo_feed.start()
        self._timer.start(33)  # ~30 FPS

    def stop(self) -> None:
        self._timer.stop()
        if self._demo_feed:
            self._demo_feed.stop()
        if self.stream:
            self.stream.stop()

    def _poll(self) -> None:
        if self.stream:
            snapshot = self.stream.get_snapshot()
            while snapshot:
                self.data_signal.emit(snapshot)
                snapshot = self.stream.get_snapshot()

    def _submit_demo_snapshot(self, snapshot: PriceSnapshot) -> None:
        self.data_signal.emit(snapshot)


def parse_args(argv: Iterable[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Standalone PyQtGraph chart worker")
    parser.add_argument("token", nargs="?", default="BTC", help="Token symbol to display")
    parser.add_argument(
        "--window",
        type=float,
        default=720.0,
        help="Window size in seconds for the rolling chart",
    )
    parser.add_argument(
        "--stdin",
        action="store_true",
        help="Read newline-delimited JSON price snapshots from stdin (default mode)",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Run synthetic data generator instead of waiting for external feed",
    )
    parser.add_argument(
        "--fps",
        type=float,
        default=30.0,
        help="Target refresh rate in frames per second",
    )
    parser.add_argument(
        "--max-points",
        type=int,
        default=6_000,
        help="Maximum number of historical points to keep per exchange",
    )
    parser.add_argument(
        "--always-on-top",
        action="store_true",
        help="Keep chart windows on top of all other windows",
    )
    return parser.parse_args(list(argv))


def main(argv: Iterable[str]) -> int:
    args = parse_args(argv)

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)

    stream: Optional[StdInJsonStream] = None
    if args.stdin and not args.demo:
        stream = StdInJsonStream(token_filter=args.token)

    controller = ChartController(token=args.token, stream=stream, demo=args.demo, always_on_top=args.always_on_top)

    for curve in controller.chart._curves.values():
        curve.max_points = args.max_points

    if args.fps > 0:
        interval_ms = max(1, int(1000.0 / args.fps))
    else:
        interval_ms = 30
    controller._timer.setInterval(interval_ms)
    controller.chart.window_seconds = args.window

    controller.start()

    exit_code = 0
    try:
        exit_code = app.exec_()
    finally:
        controller.stop()

    return exit_code


if __name__ == "__main__":  # pragma: no cover - manual invocation
    sys.exit(main(sys.argv[1:]))

