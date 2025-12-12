"""
Spread History Chart - График истории спредов между биржами
"""

import matplotlib.pyplot as plt
import matplotlib.animation as animation
from datetime import datetime
import numpy as np
import logging
import tkinter as tk
import json
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from utils.helpers import enable_dark_title_bar

logger = logging.getLogger(__name__)


class SpreadChart:
    """График для отображения истории спредов между биржами"""
    
    def __init__(self, parent_chart, spread_pairs, parent_gui=None):
        """
        Инициализация графика спредов
        
        Args:
            parent_chart: Родительский HybridChart
            spread_pairs: Список пар бирж для отслеживания (например, [('mexc', 'dex'), ('binance', 'dex')])
        """
        self.parent_chart = parent_chart
        self.spread_pairs = spread_pairs
        self.parent_gui = parent_gui
        self.running = True
        
        # История данных для каждой пары
        self.times = []
        self.spreads = {pair: [] for pair in spread_pairs}
        
        # Инициализируем историю из родительского графика
        self.initialize_history_from_parent()
        
        # ОПТИМИЗАЦИЯ: Кэш для текстовых меток - не обновляем если значение не изменилось
        self.last_label_values = {pair: None for pair in spread_pairs}
        
        # КРИТИЧЕСКАЯ ОПТИМИЗАЦИЯ: Отрисовка только при реальных изменениях спредов
        self.last_drawn_spreads = {pair: None for pair in spread_pairs}
        self.frames_without_changes = 0
        
        # ОПТИМИЗАЦИЯ: Кэш границ Y для проверки изменений (чтобы не обновлять позиции без нужды)
        self.last_ylim = None
        
        # Fill between для каждой пары (отключено по умолчанию)
        self.fill_enabled = False
        self.fills = {pair: None for pair in spread_pairs}
        
        # Timer-driven rendering - как в старой версии
        # График обновляется по таймеру каждую секунду
        self.last_update_time = 0
        self.update_throttle = 0.05  # Минимум 0.05 сек между отрисовками (20 FPS)
        
        # Таймер автосохранения
        self.auto_save_timer = None
        
        # Создаем окно Tkinter
        self.window = tk.Toplevel()
        self.window.title("Spread History Chart")
        
        # Размер как у обычных графиков
        window_width = 500
        window_height = 350
        
        # Позиционируем окно как обычные графики (каскадное расположение)
        if parent_gui and hasattr(parent_gui, 'root'):
            try:
                screen_width = parent_gui.root.winfo_screenwidth()
                screen_height = parent_gui.root.winfo_screenheight()
                
                # Вычисляем позицию для каскадного расположения
                x_position = screen_width - window_width - 20  # 20px отступ от края
                y_position = 20 + (parent_gui.open_chart_count * 370)  # Каждое окно на 370px ниже предыдущего
                
                self.window.geometry(f"{window_width}x{window_height}+{x_position}+{y_position}")
                
                # Увеличиваем счетчик открытых окон
                parent_gui.open_chart_count += 1
            except Exception as e:
                logger.error(f"Error positioning spread chart window: {e}")
                self.window.geometry(f"{window_width}x{window_height}")
        else:
            self.window.geometry(f"{window_width}x{window_height}")
        
        self.window.configure(bg='#000000')
        
        # Тёмная шапка окна (Windows)
        enable_dark_title_bar(self.window)
        
        # Флаг "поверх всех окон" (управляется из главного окна GUI)
        self.always_on_top = True
        # Начальное состояние будет установлено из GUI при регистрации
        
        # Обработчик закрытия окна
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        
        # Настройка matplotlib (размер как у обычных графиков)
        plt.style.use('dark_background')
        self.fig, self.ax = plt.subplots(figsize=(6, 4))  # Было (10, 6), теперь (6, 4) как в HybridChart
        self.fig.patch.set_facecolor('#000000')
        self.ax.set_facecolor('#000000')
        
        # Настройка графика - используем название токена из родительского графика
        token_name = getattr(parent_chart, 'token_symbol', 'Token')
        self.ax.set_title(f'{token_name}/USDT', color='white', fontsize=16, fontweight='bold')
        self.ax.set_xlabel('Time', color='white', fontsize=12)
        self.ax.set_ylabel('Spread (%)', color='white', fontsize=12)
        self.ax.tick_params(colors='white', labelsize=10)
        
        # Размещаем ось Y справа (как в обычных графиках)
        self.ax.yaxis.tick_right()
        self.ax.yaxis.set_label_position('right')
        self.ax.spines['right'].set_color('white')
        self.ax.spines['left'].set_visible(False)
        self.ax.spines['top'].set_visible(False)
        self.ax.spines['bottom'].set_color('white')
        
        # КРИТИЧЕСКАЯ ОПТИМИЗАЦИЯ: Grid убран - он жрет 30-40% производительности
        # self.ax.grid(True, alpha=0.3, linestyle='-', linewidth=0.5)
        
        # Настройка отступов графика (убираем левый отступ, добавляем правый для меток)
        self.fig.subplots_adjust(left=0.02, right=0.80, top=0.92, bottom=0.1)
        
        # Цвета для разных пар
        self.colors = [
            '#00FF00',  # Зеленый
            '#FFD700',  # Золотой
            '#0080FF',  # Синий
            '#FF00FF',  # Пурпурный
            '#FF8000',  # Оранжевый
            '#00FFFF',  # Циан
            '#FF0000',  # Красный
            '#FFFFFF',  # Белый
            '#40E0D0',  # Бирюзовый
            '#FFA500',  # Оранжевый2
        ]
        
        # Инициализация линий для каждой пары
        self.lines = {}
        self.hlines = {}  # Горизонтальные линии для текущих значений
        self.labels = {}  # Метки с текущими значениями справа
        
        for i, pair in enumerate(spread_pairs):
            label = f"{pair[0].upper()}-{pair[1].upper()}"
            color = self.colors[i % len(self.colors)]
            
            # Основная линия графика
            line, = self.ax.plot([], [], color=color, linewidth=2, label=label, alpha=0.9)
            self.lines[pair] = line
            
            # Горизонтальная направляющая линия (как в HybridChart)
            hline = self.ax.axhline(y=0, color=color, linestyle='--', alpha=0.5, linewidth=2, zorder=3)
            self.hlines[pair] = hline
            
            # Метка с текущим значением справа
            text_label = self.ax.text(
                1.01, 0, '', transform=self.ax.get_yaxis_transform(),
                va='center', ha='left', color='black', fontsize=7, fontweight='bold',
                clip_on=False, zorder=15,
                bbox=dict(boxstyle='round,pad=0.3', facecolor=color, alpha=0.9, edgecolor='white', linewidth=1)
            )
            self.labels[pair] = text_label
        
        # Добавляем легенду (меньше в 2 раза и прозрачнее)
        # Сохраняем ссылки на все линии для легенды
        self.legend_base_fontsize = 7  # Уменьшено в 2 раза (было 9)
        self.all_legend_lines = list(self.lines.values())  # Все линии для легенды
        self.all_legend_labels = [f"{pair[0].upper()}-{pair[1].upper()}" for pair in self.spread_pairs]  # Все метки для легенды
        self.ax.legend(self.all_legend_lines, self.all_legend_labels, loc='upper left', fontsize=self.legend_base_fontsize, framealpha=0.6)
        
        # Интеграция matplotlib в Tkinter (СНАЧАЛА canvas)
        self.canvas = FigureCanvasTkAgg(self.fig, master=self.window)
        self.canvas.draw()
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        
        # Добавляем панель управления ПОСЛЕ canvas (она будет внизу)
        self.setup_controls()
        
        # Загружаем настройки
        self.load_settings()
        
        logger.info(f"Spread chart initialized for pairs: {spread_pairs}")
    
    def initialize_history_from_parent(self):
        """Инициализация истории данных из родительского графика"""
        if not hasattr(self.parent_chart, 'times') or len(self.parent_chart.times) == 0:
            return
        
        # Получаем историю времени из родительского графика
        parent_times = list(self.parent_chart.times)
        
        # Получаем историю цен из родительского графика
        parent_prices = {
            'mexc': list(self.parent_chart.mexc_prices),
            'binance': list(self.parent_chart.binance_prices),
            'bybit': list(self.parent_chart.bybit_prices),
            'okx': list(self.parent_chart.okx_prices),
            'bitget': list(self.parent_chart.bitget_prices),
            'gate': list(getattr(self.parent_chart, 'gate_prices', [])),
            'bingx': list(getattr(self.parent_chart, 'bingx_prices', [])),
            'dex': list(self.parent_chart.dex_prices),
        }
        
        # Вычисляем спреды для каждой пары на основе исторических данных
        for i, time_point in enumerate(parent_times):
            self.times.append(time_point)
            
            for pair in self.spread_pairs:
                exchange1, exchange2 = pair
                
                # Получаем цены для этого момента времени
                price1 = parent_prices.get(exchange1, [None] * len(parent_times))[i] if i < len(parent_prices.get(exchange1, [])) else None
                price2 = parent_prices.get(exchange2, [None] * len(parent_times))[i] if i < len(parent_prices.get(exchange2, [])) else None
                
                # Вычисляем спред
                spread = self.calculate_spread(price1, price2)
                if spread is not None:
                    self.spreads[pair].append(spread)
                else:
                    self.spreads[pair].append(np.nan)
        
        logger.info(f"Initialized spread chart with {len(self.times)} historical data points")
    
    def setup_controls(self):
        """Настройка панели управления"""
        control_frame = tk.Frame(self.window, bg='#1a1a1a')
        control_frame.pack(fill=tk.X, padx=5, pady=5)
        
        # Кнопка сброса масштаба
        reset_btn = tk.Button(
            control_frame,
            text="Reset Zoom",
            command=self.reset_zoom,
            bg='#2a2a2a',
            fg='white',
            font=('Arial', 10),
            relief=tk.RAISED,
            bd=2
        )
        reset_btn.pack(side=tk.LEFT, padx=5)
        
        # Метка со статистикой
        self.stats_label = tk.Label(
            control_frame,
            text="Collecting data...",
            bg='#1a1a1a',
            fg='white',
            font=('Arial', 10)
        )
        self.stats_label.pack(side=tk.LEFT, padx=20)
        
        # Ползунок для размера легенды
        legend_size_label = tk.Label(
            control_frame,
            text="Legend Size:",
            bg='#1a1a1a',
            fg='white',
            font=('Arial', 9)
        )
        legend_size_label.pack(side=tk.LEFT, padx=(20, 5))
        
        self.legend_size_var = tk.IntVar(value=self.legend_base_fontsize)
        legend_size_slider = tk.Scale(
            control_frame,
            from_=3,
            to=12,
            orient=tk.HORIZONTAL,
            variable=self.legend_size_var,
            command=self.update_legend_size,
            bg='#2a2a2a',
            fg='white',
            highlightthickness=0,
            length=100,
            width=15
        )
        legend_size_slider.pack(side=tk.LEFT, padx=5)
        
        # Чекбокс для fill_between
        self.fill_enabled_var = tk.BooleanVar(value=self.fill_enabled)
        fill_checkbox = tk.Checkbutton(
            control_frame,
            text="Fill",
            variable=self.fill_enabled_var,
            command=self.toggle_fill_between,
            bg='#1a1a1a',
            fg='white',
            selectcolor='#2a2a2a',
            activebackground='#1a1a1a',
            activeforeground='white',
            font=('Arial', 9)
        )
        fill_checkbox.pack(side=tk.LEFT, padx=10)
    
    def reset_zoom(self):
        """Сброс масштаба графика (возврат к последним 1.5 минутам)"""
        from datetime import timedelta
        
        if len(self.times) > 0:
            latest_time = self.times[-1]
            window_start = latest_time - timedelta(minutes=1.5)
            
            # Устанавливаем границы оси X (последние 1.5 минуты)
            self.ax.set_xlim(window_start, latest_time)
            
            # Автомасштабирование только по Y
            self.ax.relim()
            self.ax.autoscale_view(scalex=False, scaley=True)
        else:
            # Если нет данных, используем обычное автомасштабирование
            self.ax.relim()
            self.ax.autoscale_view()
        
        self.canvas.draw()
    
    def update_legend_size(self, value):
        """Обновление размера легенды"""
        try:
            fontsize = int(value)
            
            # Пересоздаем легенду с новым размером шрифта, показывая ВСЕ пары
            legend = self.ax.get_legend()
            if legend:
                legend.remove()
            
            # Используем все линии и метки для легенды
            if hasattr(self, 'all_legend_lines') and hasattr(self, 'all_legend_labels'):
                self.ax.legend(self.all_legend_lines, self.all_legend_labels, loc='upper left', 
                              fontsize=fontsize, framealpha=0.6)
            else:
                # Если атрибуты не созданы, создаем их
                self.all_legend_lines = list(self.lines.values())
                self.all_legend_labels = [f"{pair[0].upper()}-{pair[1].upper()}" for pair in self.spread_pairs]
                self.ax.legend(self.all_legend_lines, self.all_legend_labels, loc='upper left', 
                              fontsize=fontsize, framealpha=0.6)
            
            self.canvas.draw()
                
            # Автосохранение
            self.auto_save_settings()
        except Exception as e:
            logger.error(f"Error updating legend size: {e}")
    
    def toggle_fill_between(self):
        """Переключение fill_between"""
        self.fill_enabled = self.fill_enabled_var.get()
        logger.info(f"Spread chart fill between {'enabled' if self.fill_enabled else 'disabled'}")
        
        # Автосохранение
        self.auto_save_settings()
    
    def calculate_spread(self, price1, price2):
        """Вычисление спреда в процентах"""
        if price1 is None or price2 is None or price1 <= 0:
            return None
        return ((price2 - price1) / price1) * 100
    
    def trigger_update(self):
        """
        КРИТИЧЕСКАЯ ОПТИМИЗАЦИЯ: Event-driven обновление
        Вызывается СРАЗУ когда спреды меняются (при получении данных от WebSocket)
        """
        import time
        current_time = time.time()
        
        # Throttling: не обновляем чаще чем каждые 0.05 сек (20 FPS)
        if current_time - self.last_update_time < self.update_throttle:
            return
        
        self.last_update_time = current_time
        
        # Вызываем обновление из главного потока tkinter
        if hasattr(self, 'canvas') and self.canvas:
            try:
                self.canvas.get_tk_widget().after_idle(lambda: self._event_driven_update())
            except Exception as e:
                logger.error(f"Error triggering spread chart update: {e}")
    
    def _event_driven_update(self):
        """
        EVENT-DRIVEN обновление: вызывается СРАЗУ при изменении спредов
        """
        try:
            # Обновляем данные и график
            self.update(0)
            # Немедленно перерисовываем canvas
            self.canvas.draw_idle()
        except Exception as e:
            logger.error(f"Error in event-driven spread chart update: {e}")
    
    def update(self, frame):
        """Обновление графика"""
        if not self.running:
            return
        
        current_time = datetime.now()
        
        # Получаем текущие цены из родительского графика
        prices = {
            'mexc': self.parent_chart.mexc_price,
            'binance': self.parent_chart.binance_price,
            'bybit': self.parent_chart.bybit_price,
            'okx': self.parent_chart.okx_price,
            'bitget': self.parent_chart.bitget_price,
            'gate': getattr(self.parent_chart, 'gate_price', None),
            'bingx': getattr(self.parent_chart, 'bingx_price', None),
            'dex': self.parent_chart.dex_price,
        }
        
        # КАК В СТАРОЙ ВЕРСИИ: добавляем временную метку при каждом обновлении
        has_new_data = True
        self.times.append(current_time)
        
        # Добавляем новые спреды
        for pair in self.spread_pairs:
            exchange1, exchange2 = pair
            price1 = prices.get(exchange1)
            price2 = prices.get(exchange2)
            
            spread = self.calculate_spread(price1, price2)
            if spread is not None:
                self.spreads[pair].append(spread)
            else:
                self.spreads[pair].append(np.nan)
        
        # Ограничиваем количество точек (~1 минута при добавлении каждые 30мс)
        max_points = 2000  # ~1 минута истории (2000 точек по 30мс = 60 секунд)
        if len(self.times) > max_points:
            self.times = self.times[-max_points:]
            for pair in self.spread_pairs:
                self.spreads[pair] = self.spreads[pair][-max_points:]
        
        # Обновляем линии графика
        if len(self.times) > 0:
            for pair in self.spread_pairs:
                spreads_np = np.array(self.spreads[pair])
                self.lines[pair].set_data(self.times, spreads_np)
                
                # Обновляем горизонтальные линии и метки с текущими значениями
                if len(spreads_np) > 0 and not np.isnan(spreads_np[-1]):
                    current_spread = spreads_np[-1]
                    
                    # Обновляем горизонтальную линию
                    self.hlines[pair].set_ydata([current_spread, current_spread])
                    
                    # Обновляем метку всегда (как в старой версии)
                    label_text = f"{current_spread:+.2f}%"
                    self.labels[pair].set_text(label_text)
                    
                    # Обновляем позицию всегда (как в старой версии)
                    self.labels[pair].set_position((1.01, current_spread))
                    
                    self.labels[pair].set_visible(True)
                else:
                    # Скрываем метки и линии если нет данных
                    self.hlines[pair].set_ydata([np.nan, np.nan])
                    self.labels[pair].set_visible(False)
            
            # Заливка fill_between (только если включена)
            if self.fill_enabled:
                # Удаляем старые заливки и создаем новые
                for pair in self.spread_pairs:
                    if self.fills[pair] is not None:
                        self.fills[pair].remove()
                    
                    # Создаем новую заливку
                    spreads_np = np.array(self.spreads[pair])
                    if len(spreads_np) > 0:
                        color = self.lines[pair].get_color()
                        self.fills[pair] = self.ax.fill_between(self.times, spreads_np, 0, alpha=0.2, color=color)
            else:
                # Если выключено, удаляем существующие заливки
                for pair in self.spread_pairs:
                    if self.fills[pair] is not None:
                        self.fills[pair].remove()
                        self.fills[pair] = None
            
            # Оптимизированное обновление осей - разделяем X и Y для производительности
            from datetime import timedelta
            
            # Обновляем ось X чаще (каждые 2 кадра = 60мс) для плавного движения
            if has_new_data and frame % 2 == 0:
                # Скользящее окно - показываем последние 1.5 минуты
                if len(self.times) > 0:
                    latest_time = self.times[-1]
                    window_start = latest_time - timedelta(minutes=1.5)
                    # Устанавливаем границы оси X
                    self.ax.set_xlim(window_start, latest_time)
            
            # Обновляем ось Y реже (каждые 5 кадров = 150мс) для производительности
            if has_new_data and frame % 5 == 0:
                # Автомасштабирование только по Y
                self.ax.relim()
                self.ax.autoscale_view(scalex=False, scaley=True)
            
            # Обновляем статистику
            if frame % 10 == 0:  # Обновляем каждые 10 кадров
                self.update_statistics()
            
            # КАК В СТАРОЙ ВЕРСИИ: перерисовываем всегда
            self.canvas.draw_idle()
    
    def update_statistics(self):
        """Обновление статистики на панели"""
        if len(self.times) == 0:
            return
        
        stats_text = f"Points: {len(self.times)} | "
        
        for pair in self.spread_pairs:
            spreads_np = np.array(self.spreads[pair])
            # Фильтруем NaN значения
            valid_spreads = spreads_np[~np.isnan(spreads_np)]
            
            if len(valid_spreads) > 0:
                current_spread = valid_spreads[-1]
                avg_spread = np.mean(valid_spreads)
                max_spread = np.max(valid_spreads)
                min_spread = np.min(valid_spreads)
                
                label = f"{pair[0].upper()}-{pair[1].upper()}"
                stats_text += f"{label}: {current_spread:+.2f}% (avg: {avg_spread:+.2f}%, max: {max_spread:+.2f}%, min: {min_spread:+.2f}%) | "
        
        self.stats_label.config(text=stats_text.rstrip(" | "))
    
    def start(self):
        """Запуск анимации графика"""
        logger.info("Starting spread chart animation...")
        
        # Оптимизированный режим - как в основном графике
        # График обновляется каждые 30мс (33 FPS) для плавного движения
        self.ani = animation.FuncAnimation(
            self.fig,
            self.update,
            interval=30,  # 30мс - обновление каждые 30мс (33 FPS)
            blit=False,
            cache_frame_data=False
        )
        
        logger.info("Spread chart animation started")
    
    def update_visibility(self, exchange_visibility):
        """Обновление видимости линий спредов на основе видимости бирж"""
        for pair in self.spread_pairs:
            exchange1, exchange2 = pair
            
            # Показываем линию только если обе биржи в паре видимы
            visible = exchange_visibility.get(exchange1, True) and exchange_visibility.get(exchange2, True)
            
            # Обновляем видимость линии, горизонтальной направляющей и метки
            if pair in self.lines:
                self.lines[pair].set_visible(visible)
                    
            if pair in self.hlines:
                self.hlines[pair].set_visible(visible)
            if pair in self.labels:
                self.labels[pair].set_visible(visible)
        
        # ВАЖНО: Легенда всегда показывает ВСЕ пары спредов, независимо от видимости
        # Это позволяет пользователю видеть все доступные спреды и управлять их видимостью
        # Убеждаемся, что атрибуты легенды существуют (они создаются в __init__)
        if not hasattr(self, 'all_legend_lines') or not hasattr(self, 'all_legend_labels'):
            self.all_legend_lines = list(self.lines.values())
            self.all_legend_labels = [f"{pair[0].upper()}-{pair[1].upper()}" for pair in self.spread_pairs]
        
        # Обновляем легенду со всеми линиями, но с текущим размером шрифта
        legend = self.ax.get_legend()
        if legend:
            legend.remove()
        fontsize = self.legend_size_var.get() if hasattr(self, 'legend_size_var') else self.legend_base_fontsize
        self.ax.legend(self.all_legend_lines, self.all_legend_labels, loc='upper left', 
                      fontsize=fontsize, framealpha=0.6)
        
        # Перерисовываем график
        if hasattr(self, 'canvas') and self.canvas:
            self.canvas.draw_idle()
        
        logger.info(f"Spread chart visibility updated: {exchange_visibility}")
    
    def save_settings(self):
        """Сохранение настроек в файл"""
        try:
            settings = {
                'fill_enabled': self.fill_enabled,
                'legend_size': self.legend_size_var.get() if hasattr(self, 'legend_size_var') else 7
            }
            
            with open('spread_chart_settings.json', 'w', encoding='utf-8') as f:
                json.dump(settings, f, indent=2, ensure_ascii=False)
            
            logger.info("Spread chart settings saved")
        except Exception as e:
            logger.error(f"Error saving spread chart settings: {e}")
    
    def auto_save_settings(self):
        """Автоматическое сохранение с задержкой (debouncing)"""
        # Отменяем предыдущий таймер если есть
        if self.auto_save_timer is not None:
            self.window.after_cancel(self.auto_save_timer)
        
        # Запускаем новый таймер на 500мс
        self.auto_save_timer = self.window.after(500, self.save_settings)
    
    def load_settings(self):
        """Загрузка настроек из файла"""
        try:
            with open('spread_chart_settings.json', 'r', encoding='utf-8') as f:
                settings = json.load(f)
            
            # Загружаем fill_enabled
            if 'fill_enabled' in settings:
                self.fill_enabled = settings['fill_enabled']
                if hasattr(self, 'fill_enabled_var'):
                    self.fill_enabled_var.set(self.fill_enabled)
            
            # Загружаем legend_size
            if 'legend_size' in settings and hasattr(self, 'legend_size_var'):
                self.legend_size_var.set(settings['legend_size'])
                self.update_legend_size(settings['legend_size'])
            
            logger.info(f"Spread chart settings loaded: fill_enabled={self.fill_enabled}")
        except FileNotFoundError:
            logger.info("No saved spread chart settings found, using defaults")
        except Exception as e:
            logger.error(f"Error loading spread chart settings: {e}")
    
    def close(self):
        """Закрытие окна графика"""
        logger.info("Closing spread chart...")
        self.running = False
        
        # Останавливаем анимацию
        if hasattr(self, 'ani') and self.ani:
            self.ani.event_source.stop()
            self.ani = None
        
        # Удаляем из списка spread charts в GUI
        if hasattr(self.parent_chart, 'parent_gui') and self.parent_chart.parent_gui:
            gui = self.parent_chart.parent_gui
            if hasattr(gui, 'spread_charts') and self in gui.spread_charts:
                gui.spread_charts.remove(self)
                logger.info("Removed spread chart from GUI tracking list")
        
        # Закрываем окно
        self.window.destroy()
        
        logger.info("Spread chart closed")

