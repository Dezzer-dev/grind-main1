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
from tkinter import ttk, messagebox, simpledialog
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
import os
import queue
import pyperclip

logger = logging.getLogger(__name__)


class TokenDialog:
    def __init__(self, parent):
        self.result = None
        
        # Создаем диалоговое окно
        self.dialog = tk.Toplevel(parent)
        self.dialog.title("Add New Token")
        self.dialog.geometry("400x300")
        self.dialog.configure(bg='#2b2b2b')
        self.dialog.transient(parent)
        self.dialog.grab_set()
        
        # Центрируем окно
        self.dialog.geometry("+%d+%d" % (parent.winfo_rootx() + 50, parent.winfo_rooty() + 50))
        
        self.setup_ui()
    
    def setup_ui(self):
        main_frame = ttk.Frame(self.dialog, padding="20")
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # Заголовок
        ttk.Label(main_frame, text="Add New Token", 
                 font=('Arial', 14, 'bold')).pack(pady=(0, 20))
        
        # Поля ввода
        ttk.Label(main_frame, text="Token Name:", 
                 font=('Arial', 10, 'bold')).pack(anchor=tk.W, pady=(0, 5))
        self.name_entry = ttk.Entry(main_frame, width=40, font=('Arial', 10))
        self.name_entry.pack(fill=tk.X, pady=(0, 10))
        
        ttk.Label(main_frame, text="Token Address:", 
                 font=('Arial', 10, 'bold')).pack(anchor=tk.W, pady=(0, 5))
        self.address_entry = ttk.Entry(main_frame, width=40, font=('Arial', 10))
        self.address_entry.pack(fill=tk.X, pady=(0, 10))
        
        ttk.Label(main_frame, text="Blockchain:", 
                 font=('Arial', 10, 'bold')).pack(anchor=tk.W, pady=(0, 5))
        self.chain_combobox = ttk.Combobox(main_frame, width=37, font=('Arial', 10))
        self.chain_combobox['values'] = ['BSC', 'Ethereum', 'Solana', 'Polygon', 'Arbitrum', 'Optimism']
        self.chain_combobox.set('BSC')
        self.chain_combobox.pack(fill=tk.X, pady=(0, 10))
        
        ttk.Label(main_frame, text="Description (optional):", 
                 font=('Arial', 10, 'bold')).pack(anchor=tk.W, pady=(0, 5))
        self.description_entry = ttk.Entry(main_frame, width=40, font=('Arial', 10))
        self.description_entry.pack(fill=tk.X, pady=(0, 20))
        
        # Кнопки
        button_frame = ttk.Frame(main_frame)
        button_frame.pack(fill=tk.X)
        
        ttk.Button(button_frame, text="Cancel", 
                  command=self.cancel).pack(side=tk.RIGHT, padx=(5, 0))
        ttk.Button(button_frame, text="Add Token", 
                  command=self.add_token).pack(side=tk.RIGHT)
        
        # Фокус на первое поле
        self.name_entry.focus()
        
        # Привязка Enter
        self.name_entry.bind('<Return>', lambda e: self.address_entry.focus())
        self.address_entry.bind('<Return>', lambda e: self.chain_combobox.focus())
        self.chain_combobox.bind('<Return>', lambda e: self.description_entry.focus())
        self.description_entry.bind('<Return>', lambda e: self.add_token())
    
    def add_token(self):
        """Добавление токена"""
        name = self.name_entry.get().strip().upper()
        address = self.address_entry.get().strip()
        chain = self.chain_combobox.get().strip()
        description = self.description_entry.get().strip()
        
        if not name or not address or not chain:
            messagebox.showerror("Error", "Please fill in all required fields")
            return
        
        self.result = {
            'name': name,
            'address': address,
            'chain': chain,
            'description': description
        }
        
        self.dialog.destroy()
    
    def cancel(self):
        """Отмена"""
        self.dialog.destroy()


class BlacklistDialog:
    def __init__(self, parent, monitor, gui):
        self.monitor = monitor
        self.gui = gui
        self.result = None
        
        # Хранилище для всех токенов (для фильтрации)
        self.all_available_tokens = []
        self.all_blacklisted_tokens = []
        
        # Создаем диалоговое окно
        self.dialog = tk.Toplevel(parent)
        self.dialog.title("Token Blacklist Management")
        self.dialog.geometry("800x750")
        self.dialog.configure(bg='#2b2b2b')
        self.dialog.transient(parent)
        self.dialog.grab_set()
        
        # Центрируем окно
        self.dialog.geometry("+%d+%d" % (parent.winfo_rootx() + 50, parent.winfo_rooty() + 50))
        
        self.setup_ui()
    
    def setup_ui(self):
        main_frame = ttk.Frame(self.dialog, padding="20")
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # Заголовок
        ttk.Label(main_frame, text="Token Blacklist Management", 
                 font=('Arial', 14, 'bold')).pack(pady=(0, 20))
        
        # Информация
        info_label = ttk.Label(main_frame, text="Blacklisted tokens will be excluded from monitoring and spread table", 
                              font=('Arial', 9), foreground='gray')
        info_label.pack(anchor=tk.W, pady=(0, 10))
        
        # Список всех токенов
        ttk.Label(main_frame, text="Available Tokens:", 
                 font=('Arial', 10, 'bold')).pack(anchor=tk.W, pady=(10, 5))
        
        # Фрейм для списков
        lists_frame = ttk.Frame(main_frame)
        lists_frame.pack(fill=tk.BOTH, expand=True, pady=10)
        
        # Левая колонка - доступные токены
        left_frame = ttk.LabelFrame(lists_frame, text="Available Tokens", padding="10")
        left_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 10))
        
        # Поле поиска для доступных токенов
        search_frame_left = ttk.Frame(left_frame)
        search_frame_left.pack(fill=tk.X, pady=(0, 5))
        ttk.Label(search_frame_left, text="🔍", font=('Arial', 10)).pack(side=tk.LEFT, padx=(0, 5))
        self.available_search_var = tk.StringVar()
        self.available_search_var.trace('w', lambda *args: self.filter_available_tokens())
        available_search_entry = ttk.Entry(search_frame_left, textvariable=self.available_search_var, font=('Arial', 9))
        available_search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        
        # Счетчик для доступных токенов
        self.available_count_label = ttk.Label(left_frame, text="", font=('Arial', 8), foreground='gray')
        self.available_count_label.pack(anchor=tk.W, pady=(2, 5))
        
        # Список доступных токенов
        self.available_listbox = tk.Listbox(left_frame, height=12, font=('Arial', 9))
        self.available_listbox.pack(fill=tk.BOTH, expand=True)
        
        # Скроллбар для левого списка
        left_scrollbar = ttk.Scrollbar(left_frame, orient=tk.VERTICAL, command=self.available_listbox.yview)
        self.available_listbox.configure(yscrollcommand=left_scrollbar.set)
        left_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        
        # Правая колонка - черный список
        right_frame = ttk.LabelFrame(lists_frame, text="Blacklisted Tokens", padding="10")
        right_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)
        
        # Поле поиска для черного списка
        search_frame_right = ttk.Frame(right_frame)
        search_frame_right.pack(fill=tk.X, pady=(0, 5))
        ttk.Label(search_frame_right, text="🔍", font=('Arial', 10)).pack(side=tk.LEFT, padx=(0, 5))
        self.blacklisted_search_var = tk.StringVar()
        self.blacklisted_search_var.trace('w', lambda *args: self.filter_blacklisted_tokens())
        blacklisted_search_entry = ttk.Entry(search_frame_right, textvariable=self.blacklisted_search_var, font=('Arial', 9))
        blacklisted_search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        
        # Счетчик для черного списка
        self.blacklisted_count_label = ttk.Label(right_frame, text="", font=('Arial', 8), foreground='gray')
        self.blacklisted_count_label.pack(anchor=tk.W, pady=(2, 5))
        
        # Список токенов в черном списке
        self.blacklisted_listbox = tk.Listbox(right_frame, height=12, font=('Arial', 9))
        self.blacklisted_listbox.pack(fill=tk.BOTH, expand=True)
        
        # Скроллбар для правого списка
        right_scrollbar = ttk.Scrollbar(right_frame, orient=tk.VERTICAL, command=self.blacklisted_listbox.yview)
        self.blacklisted_listbox.configure(yscrollcommand=right_scrollbar.set)
        right_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        
        # Кнопки управления
        buttons_frame = ttk.Frame(main_frame)
        buttons_frame.pack(fill=tk.X, pady=10)
        
        ttk.Button(buttons_frame, text="➡ Add to Blacklist", 
                  command=self.add_to_blacklist).pack(side=tk.LEFT, padx=5)
        ttk.Button(buttons_frame, text="⬅ Remove from Blacklist", 
                  command=self.remove_from_blacklist).pack(side=tk.LEFT, padx=5)
        ttk.Button(buttons_frame, text="🔄 Refresh Lists", 
                  command=self.refresh_lists).pack(side=tk.LEFT, padx=5)
        
        # Кнопки закрытия
        close_frame = ttk.Frame(main_frame)
        close_frame.pack(fill=tk.X, pady=(20, 0))
        
        ttk.Button(close_frame, text="Close", 
                  command=self.dialog.destroy).pack(side=tk.RIGHT)
        
        # Заполняем списки
        self.refresh_lists()
    
    def refresh_lists(self):
        """Обновление списков токенов"""
        # Получаем черный список
        blacklisted = set(self.monitor.get_blacklisted_tokens())
        
        # Сохраняем все доступные токены
        self.all_available_tokens = []
        for token in self.gui.tokens_data:
            token_name = token['name']
            if token_name not in blacklisted:
                display_text = f"{token_name} ({token['chain']})"
                self.all_available_tokens.append(display_text)
        
        # Сохраняем все токены из черного списка
        self.all_blacklisted_tokens = []
        for token_name in blacklisted:
            # Находим информацию о токене
            token_info = None
            for token in self.gui.tokens_data:
                if token['name'] == token_name:
                    token_info = token
                    break
            
            if token_info:
                display_text = f"{token_name} ({token_info['chain']})"
            else:
                display_text = token_name
            
            self.all_blacklisted_tokens.append(display_text)
        
        # Применяем фильтры
        self.filter_available_tokens()
        self.filter_blacklisted_tokens()
    
    def filter_available_tokens(self):
        """Фильтрация доступных токенов по поисковому запросу"""
        search_text = self.available_search_var.get().lower()
        
        # Очищаем список
        self.available_listbox.delete(0, tk.END)
        
        # Заполняем отфильтрованными токенами
        count = 0
        for token_text in self.all_available_tokens:
            if search_text in token_text.lower():
                self.available_listbox.insert(tk.END, token_text)
                count += 1
        
        # Обновляем счетчик
        total = len(self.all_available_tokens)
        if search_text:
            self.available_count_label.config(text=f"Showing {count} of {total} tokens")
        else:
            self.available_count_label.config(text=f"Total: {total} tokens")
    
    def filter_blacklisted_tokens(self):
        """Фильтрация токенов в черном списке по поисковому запросу"""
        search_text = self.blacklisted_search_var.get().lower()
        
        # Очищаем список
        self.blacklisted_listbox.delete(0, tk.END)
        
        # Заполняем отфильтрованными токенами
        count = 0
        for token_text in self.all_blacklisted_tokens:
            if search_text in token_text.lower():
                self.blacklisted_listbox.insert(tk.END, token_text)
                count += 1
        
        # Обновляем счетчик
        total = len(self.all_blacklisted_tokens)
        if search_text:
            self.blacklisted_count_label.config(text=f"Showing {count} of {total} tokens")
        else:
            self.blacklisted_count_label.config(text=f"Total: {total} tokens")
    
    def add_to_blacklist(self):
        """Добавление токена в черный список"""
        selection = self.available_listbox.curselection()
        if not selection:
            messagebox.showwarning("Warning", "Please select a token to add to blacklist")
            return
        
        # Получаем выбранный токен
        selected_text = self.available_listbox.get(selection[0])
        token_name = selected_text.split(' (')[0]  # Извлекаем имя токена
        
        # Добавляем в черный список
        self.monitor.add_to_blacklist(token_name)
        
        # Обновляем списки
        self.refresh_lists()
        
        # Обновляем таблицу спредов
        if hasattr(self.gui, 'spread_tree'):
            self.gui.update_spread_table()
        
        # messagebox.showinfo("Success", f"Token {token_name} added to blacklist")  # Отключено по запросу пользователя
    
    def remove_from_blacklist(self):
        """Удаление токена из черного списка"""
        selection = self.blacklisted_listbox.curselection()
        if not selection:
            messagebox.showwarning("Warning", "Please select a token to remove from blacklist")
            return
        
        # Получаем выбранный токен
        selected_text = self.blacklisted_listbox.get(selection[0])
        token_name = selected_text.split(' (')[0]  # Извлекаем имя токена
        
        # Удаляем из черного списка
        self.monitor.remove_from_blacklist(token_name)
        
        # Обновляем списки
        self.refresh_lists()
        
        # Обновляем таблицу спредов
        if hasattr(self.gui, 'spread_tree'):
            self.gui.update_spread_table()
        
        # messagebox.showinfo("Success", f"Token {token_name} removed from blacklist")  # Отключено по запросу пользователя


class MonitorSettingsDialog:
    def __init__(self, parent, monitor):
        self.monitor = monitor
        self.result = None
        
        # Создаем диалоговое окно
        self.dialog = tk.Toplevel(parent)
        self.dialog.title("Monitor Settings")
        self.dialog.geometry("450x450")
        self.dialog.configure(bg='#2b2b2b')
        self.dialog.transient(parent)
        self.dialog.grab_set()
        
        # Центрируем окно
        self.dialog.geometry("+%d+%d" % (parent.winfo_rootx() + 50, parent.winfo_rooty() + 50))
        
        self.setup_ui()
    
    def setup_ui(self):
        main_frame = ttk.Frame(self.dialog, padding="20")
        main_frame.pack(fill=tk.BOTH, expand=True)
        
        # Заголовок
        ttk.Label(main_frame, text="Background Monitor Settings", 
                 font=('Arial', 14, 'bold')).pack(pady=(0, 20))
        
        # Настройки
        ttk.Label(main_frame, text="Spread Threshold (%):", 
                 font=('Arial', 10, 'bold')).pack(anchor=tk.W, pady=(0, 5))
        self.threshold_var = tk.StringVar(value=str(self.monitor.spread_threshold))
        self.threshold_entry = ttk.Entry(main_frame, textvariable=self.threshold_var, width=40, font=('Arial', 10))
        self.threshold_entry.pack(fill=tk.X, pady=(0, 10))
        
        ttk.Label(main_frame, text="Alert Reset Threshold (%):", 
                 font=('Arial', 10, 'bold')).pack(anchor=tk.W, pady=(0, 5))
        alert_reset_threshold = getattr(self.monitor, 'alert_reset_threshold', 3.0)
        self.alert_reset_threshold_var = tk.StringVar(value=str(alert_reset_threshold))
        self.alert_reset_threshold_entry = ttk.Entry(main_frame, textvariable=self.alert_reset_threshold_var, width=40, font=('Arial', 10))
        self.alert_reset_threshold_entry.pack(fill=tk.X, pady=(0, 5))
        ttk.Label(main_frame, text="⚠️ Alert state resets when spread drops below this value", 
                 font=('Arial', 8), foreground='gray').pack(anchor=tk.W, pady=(0, 10))
        
        ttk.Label(main_frame, text="Monitor Interval (seconds):", 
                 font=('Arial', 10, 'bold')).pack(anchor=tk.W, pady=(0, 5))
        self.interval_var = tk.StringVar(value=str(self.monitor.monitor_interval))
        self.interval_entry = ttk.Entry(main_frame, textvariable=self.interval_var, width=40, font=('Arial', 10))
        self.interval_entry.pack(fill=tk.X, pady=(0, 10))
        
        ttk.Label(main_frame, text="Max Monitored Tokens (performance):", 
                 font=('Arial', 10, 'bold')).pack(anchor=tk.W, pady=(0, 5))
        self.max_tokens_var = tk.StringVar(value=str(self.monitor.max_monitored_tokens))
        self.max_tokens_entry = ttk.Entry(main_frame, textvariable=self.max_tokens_var, width=40, font=('Arial', 10))
        self.max_tokens_entry.pack(fill=tk.X, pady=(0, 5))
        ttk.Label(main_frame, text="⚠️ Lower = better performance, Higher = more coverage", 
                 font=('Arial', 8), foreground='gray').pack(anchor=tk.W, pady=(0, 10))
        
        # Чекбокс для автоматического открытия графиков
        self.auto_open_var = tk.BooleanVar(value=self.monitor.auto_open_charts)
        auto_open_check = ttk.Checkbutton(main_frame, text="Auto-open charts on high spread", 
                                        variable=self.auto_open_var)
        auto_open_check.pack(anchor=tk.W, pady=(0, 10))
        
        # Чекбокс для отключения алертов
        self.disable_alerts_var = tk.BooleanVar(value=getattr(self.monitor, 'disable_alerts', False))
        disable_alerts_check = ttk.Checkbutton(main_frame, text="Disable high spread alerts", 
                                             variable=self.disable_alerts_var)
        disable_alerts_check.pack(anchor=tk.W, pady=(0, 20))
        
        # Кнопки
        button_frame = ttk.Frame(main_frame)
        button_frame.pack(fill=tk.X)
        
        ttk.Button(button_frame, text="Cancel", 
                  command=self.cancel).pack(side=tk.RIGHT, padx=(5, 0))
        ttk.Button(button_frame, text="Save Settings", 
                  command=self.save_settings).pack(side=tk.RIGHT)
        
        # Фокус на первое поле
        self.threshold_entry.focus()
    
    def save_settings(self):
        """Сохранение настроек"""
        try:
            threshold = float(self.threshold_var.get())
            alert_reset_threshold = float(self.alert_reset_threshold_var.get())
            interval = float(self.interval_var.get())
            max_tokens = int(self.max_tokens_var.get())
            auto_open = self.auto_open_var.get()
            disable_alerts = self.disable_alerts_var.get()
            
            if threshold <= 0 or interval <= 0 or max_tokens <= 0 or alert_reset_threshold <= 0:
                messagebox.showerror("Error", "Values must be positive numbers")
                return
            
            if alert_reset_threshold >= threshold:
                messagebox.showerror("Error", "Alert Reset Threshold must be less than Spread Threshold")
                return
            
            if max_tokens > 1000:
                messagebox.showwarning("Warning", "Very high token count may cause performance issues!")
            
            self.monitor.update_settings(threshold, interval, auto_open, disable_alerts, max_tokens, alert_reset_threshold)
            messagebox.showinfo("Success", f"Settings saved! Restart monitoring to apply token limit change.")
            self.dialog.destroy()
            
        except ValueError:
            messagebox.showerror("Error", "Please enter valid numbers")
    
    def cancel(self):
        """Отмена"""
        self.dialog.destroy()


