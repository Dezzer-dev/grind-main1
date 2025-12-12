"""Application configuration and constants"""

# Exchange color schemes
EXCHANGE_COLORS = {
    'mexc': {
        'line': '#00FF00',
        'badge_bg': '#1e7f2e',
        'label_bg': '#154c1d'
    },
    'binance': {
        'line': '#FFD700',
        'badge_bg': '#B8860B',
        'label_bg': '#8B6914'
    },
    'bybit': {
        'line': '#0080FF',
        'badge_bg': '#1a3d66',
        'label_bg': '#1a3d66'
    },
    'okx': {
        'line': '#FFFFFF',
        'badge_bg': '#FFFFFF',
        'label_bg': '#FFFFFF'
    },
    'bitget': {
        'line': '#40E0D0',
        'badge_bg': '#40E0D0',
        'label_bg': '#40E0D0'
    },
    'gate': {
        'line': '#FF7F50',
        'badge_bg': '#CD5C5C',
        'label_bg': '#CD5C5C'
    },
    'bingx': {
        'line': '#FF00FF',
        'badge_bg': '#8B008B',
        'label_bg': '#4B0082'
    },
    'dex': {
        'line': '#FF0000',
        'badge_bg': '#9e2e2e',
        'label_bg': '#6b1f1f'
    }
}

# WebSocket configurations
WEBSOCKET_CONFIGS = {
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
        'max_symbols_per_connection': 300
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

# Default exchange visibility settings
DEFAULT_EXCHANGE_VISIBILITY = {
    'mexc': True,
    'binance': True,
    'bybit': True,
    'okx': True,
    'bitget': True,
    'gate': True,
    'bingx': True,
    'dex': True
}

# Chart settings
CHART_MAX_POINTS = 1800  # 5 minutes of history (1800 точек × 0.1 сек)
CHART_ANIMATION_INTERVAL = 100  # milliseconds (используется только как fallback)
CHART_Y_MARGIN = 0.5
CHART_X_MARGIN = 0.0

# External chart rendering
USE_EXTERNAL_CHART = True

# Monitoring settings
MONITOR_SPREAD_THRESHOLD = 5.0  # percent
MONITOR_INTERVAL = 2.0  # seconds (используется только как fallback)
MONITOR_MAX_TOKENS = 2000
MONITOR_HISTORY_DURATION = 5 * 60  # 5 minutes in seconds

# Files
TOKENS_FILE = 'tokens.json'
BLACKLIST_FILE = 'blacklist.json'
CHART_SETTINGS_FILE = 'chart_settings.json'

