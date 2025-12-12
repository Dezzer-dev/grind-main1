#!/usr/bin/env python3
"""
Проверка новых фьючерсов онлайн с правильным сравнением
Учитывает что токены могут называться по-разному на разных биржах
"""

import requests
import json
import time
import os


class FuturesChecker:
    OKX_SEARCH_API = "https://web3.okx.com/priapi/v2/wallet/search/unified"
    OKX_SEARCH_SOURCES = ["token", "address", "discover"]
    DEX_LOOKUP_DELAY = 0.25
    DEX_LOOKUP_MIN_SYMBOL_LENGTH = 2
    DEX_LOOKUP_MAX_PER_RUN = 350
    MAX_SPREAD_PERCENT = 25.0
    OKX_CHAIN_ID_MAP = {
        1: "Ethereum",
        10: "Optimism",
        25: "Cronos",
        56: "BSC",
        57: "Syscoin",
        66: "OKX Chain",
        100: "Gnosis",
        128: "HECO",
        137: "Polygon",
        169: "Manta",
        196: "OKX Chain",
        204: "opBNB",
        250: "Fantom",
        324: "zkSync Era",
        420: "Optimism Goerli",
        5000: "Mantle",
        5001: "Mantle Testnet",
        5003: "Mantle",
        513100: "Venom",
        1101: "Linea",
        1284: "Moonbeam",
        1285: "Moonriver",
        167000: "Taiko",
        42161: "Arbitrum",
        42170: "Arbitrum Nova",
        42220: "Celo",
        43114: "Avalanche",
        59144: "Linea",
        81457: "Blast",
        8453: "Base",
        16718: "Bitgert",
        534352: "Scroll",
        34443: "Mode",
        324845: "Ancient8",
        501: "Solana",
        2012: "Sui",
        2011: "Aptos",
        398: "Near",
        7070: "X Layer",
        30: "RSK",
        "solana": "Solana",
        "ethereum": "Ethereum",
        "eth": "Ethereum",
        "bsc": "BSC",
        "polygon": "Polygon",
        "matic": "Polygon",
        "aptos": "Aptos",
        "sui": "Sui",
        "ton": "TON",
        "tron": "Tron",
        "okc": "OKX Chain",
    }

    def __init__(self, target_file="all_futures_new_format.json"):
        self.target_file = target_file
        self.online_futures = {}
        self.dex_token_metadata = {}
        self.dex_lookup_cache = {}
        self.last_dex_updates_count = 0
        self.dex_lookup_attempts = 0
        self.dex_lookup_limit_hit = False
        self.dex_lookup_skipped_count = 0
        self.exchange_prices_cache = {}  # {token_name: {exchange: price}}

    
    def fetch_binance_futures(self):
        """Получить все фьючерсные контракты с Binance"""
        try:
            url = "https://fapi.binance.com/fapi/v1/exchangeInfo"
            response = requests.get(url, timeout=10)
            data = response.json()
            
            futures = []
            for symbol_info in data['symbols']:
                if symbol_info['status'] == 'TRADING' and symbol_info['contractType'] == 'PERPETUAL':
                    if symbol_info['quoteAsset'] == 'USDT':
                        base_asset = symbol_info['baseAsset']
                        futures.append(base_asset)
            return futures
        except Exception as e:
            print(f"✗ Ошибка Binance: {e}")
            return []
    
    def fetch_bybit_futures(self):
        """Получить все фьючерсные контракты с Bybit"""
        try:
            url = "https://api.bybit.com/v5/market/instruments-info"
            params = {'category': 'linear'}
            response = requests.get(url, params=params, timeout=10)
            data = response.json()
            
            futures = []
            if data['retCode'] == 0:
                for item in data['result']['list']:
                    if item['quoteCoin'] == 'USDT' and item['status'] == 'Trading':
                        base_asset = item['baseCoin']
                        futures.append(base_asset)
            return futures
        except Exception as e:
            print(f"✗ Ошибка Bybit: {e}")
            return []
    
    def fetch_okx_futures(self):
        """Получить все фьючерсные контракты с OKX"""
        try:
            url = "https://www.okx.com/api/v5/public/instruments"
            params = {'instType': 'SWAP'}
            response = requests.get(url, params=params, timeout=10)
            data = response.json()
            
            futures = []
            if data['code'] == '0':
                for item in data['data']:
                    if item['settleCcy'] == 'USDT' and item['state'] == 'live':
                        parts = item['instId'].split('-')
                        if len(parts) >= 2:
                            base_asset = parts[0]
                            futures.append(base_asset)
            return futures
        except Exception as e:
            print(f"✗ Ошибка OKX: {e}")
            return []
    
    def fetch_mexc_futures(self):
        """Получить все фьючерсные контракты с MEXC"""
        try:
            url = "https://contract.mexc.com/api/v1/contract/detail"
            response = requests.get(url, timeout=15)
            data = response.json()
            
            futures = []
            if data.get('success') and 'data' in data:
                for item in data['data']:
                    if item.get('quoteCoin') == 'USDT' and item.get('state') == 0:
                        base_asset = item.get('baseCoin')
                        if base_asset:
                            futures.append(base_asset)
            return futures
        except Exception as e:
            print(f"✗ Ошибка MEXC: {e}")
            return []
    
    def fetch_bitget_futures(self):
        """Получить все фьючерсные контракты с Bitget"""
        try:
            url = "https://api.bitget.com/api/v2/mix/market/contracts"
            params = {'productType': 'USDT-FUTURES'}
            response = requests.get(url, params=params, timeout=10)
            data = response.json()
            
            futures = []
            if data['code'] == '00000':
                for item in data['data']:
                    if item['quoteCoin'] == 'USDT':
                        base_asset = item['baseCoin']
                        futures.append(base_asset)
            return futures
        except Exception as e:
            print(f"✗ Ошибка Bitget: {e}")
            return []
    
    def fetch_bingx_futures(self):
        """Получить все фьючерсные контракты с BingX"""
        try:
            url = "https://open-api.bingx.com/openApi/swap/v2/quote/contracts"
            response = requests.get(url, timeout=10)
            data = response.json()
            
            futures = []
            if data.get('code') == 0:
                for item in data.get('data', []):
                    symbol = item.get('symbol', '')
                    if symbol.endswith('-USDT'):
                        base_asset = symbol.replace('-USDT', '')
                        futures.append(base_asset)
            return futures
        except Exception as e:
            print(f"✗ Ошибка BingX: {e}")
            return []
    
    def fetch_all_futures_online(self):
        """Получить фьючерсы со всех бирж"""
        print("\n🌐 Получаю фьючерсы с бирж...")
        
        all_futures = {}
        total_by_exchange = {}
        
        # Binance
        print("  Binance...", end=" ", flush=True)
        binance = self.fetch_binance_futures()
        total_by_exchange['Binance'] = len(binance)
        all_futures['binance'] = {token: [token] for token in binance}
        print(f"✓ {len(binance)} токенов")
        
        time.sleep(0.5)
        
        # Bybit
        print("  Bybit...", end=" ", flush=True)
        bybit = self.fetch_bybit_futures()
        total_by_exchange['Bybit'] = len(bybit)
        all_futures['bybit'] = {token: [token] for token in bybit}
        print(f"✓ {len(bybit)} токенов")
        
        time.sleep(0.5)
        
        # OKX
        print("  OKX...", end=" ", flush=True)
        okx = self.fetch_okx_futures()
        total_by_exchange['OKX'] = len(okx)
        all_futures['okx'] = {token: [token] for token in okx}
        print(f"✓ {len(okx)} токенов")
        
        time.sleep(0.5)
        
        # MEXC
        print("  MEXC...", end=" ", flush=True)
        mexc = self.fetch_mexc_futures()
        total_by_exchange['MEXC'] = len(mexc)
        all_futures['mexc'] = {token: [token] for token in mexc}
        print(f"✓ {len(mexc)} токенов")
        
        time.sleep(0.5)
        
        # Bitget
        print("  Bitget...", end=" ", flush=True)
        bitget = self.fetch_bitget_futures()
        total_by_exchange['Bitget'] = len(bitget)
        all_futures['bitget'] = {token: [token] for token in bitget}
        print(f"✓ {len(bitget)} токенов")
        
        time.sleep(0.5)
        
        # BingX
        print("  BingX...", end=" ", flush=True)
        bingx = self.fetch_bingx_futures()
        total_by_exchange['BingX'] = len(bingx)
        all_futures['bingx'] = {token: [token] for token in bingx}
        print(f"✓ {len(bingx)} токенов")
        
        return all_futures, total_by_exchange
    
    def normalize_token_name(self, token_name):
        """Убрать префиксы из имени токена"""
        token_name = token_name.upper()
        prefixes = ['1000000', '100000', '10000', '1000', '000']
        for prefix in prefixes:
            if token_name.startswith(prefix):
                return token_name[len(prefix):]
        return token_name

    def map_okx_chain(self, chain_id):
        if chain_id in (None, ""):
            return "Unknown"

        chain_str = str(chain_id).strip()
        try:
            chain_int = int(chain_str)
        except ValueError:
            chain_int = None

        if chain_int is not None and chain_int in self.OKX_CHAIN_ID_MAP:
            return self.OKX_CHAIN_ID_MAP[chain_int]

        if chain_str in self.OKX_CHAIN_ID_MAP:
            return self.OKX_CHAIN_ID_MAP[chain_str]

        if chain_int is not None:
            return str(chain_int)

        return chain_str or "Unknown"

    def to_float(self, value):
        if value is None:
            return 0.0
        try:
            if isinstance(value, str):
                value = value.replace(',', '').strip()
            return float(value)
        except (TypeError, ValueError):
            return 0.0

    def fetch_all_exchange_prices(self):
        """Получить ВСЕ цены с бирж пакетно одним запросом"""
        print("  📊 Загружаю цены с бирж...", end=" ", flush=True)
        prices_cache = {}
        
        try:
            # Binance
            url = "https://fapi.binance.com/fapi/v1/ticker/price"
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                for item in data:
                    symbol = item['symbol']
                    if symbol.endswith('USDT'):
                        token_name = symbol[:-4]
                        normalized = self.normalize_token_name(token_name)
                        if normalized not in prices_cache:
                            prices_cache[normalized] = {}
                        prices_cache[normalized]['binance'] = self.to_float(item.get('price'))
        except Exception:
            pass
        
        try:
            # Bybit
            url = "https://api.bybit.com/v5/market/tickers?category=linear"
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                if data.get('retCode') == 0:
                    for item in data.get('result', {}).get('list', []):
                        symbol = item.get('symbol', '')
                        if symbol.endswith('USDT'):
                            token_name = symbol[:-4]
                            normalized = self.normalize_token_name(token_name)
                            if normalized not in prices_cache:
                                prices_cache[normalized] = {}
                            prices_cache[normalized]['bybit'] = self.to_float(item.get('lastPrice'))
        except Exception:
            pass
        
        try:
            # OKX
            url = "https://www.okx.com/api/v5/market/tickers?instType=SWAP"
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                if data.get('code') == '0':
                    for item in data.get('data', []):
                        inst_id = item.get('instId', '')
                        if inst_id.endswith('-USDT-SWAP'):
                            token_name = inst_id[:-10]
                            normalized = self.normalize_token_name(token_name)
                            if normalized not in prices_cache:
                                prices_cache[normalized] = {}
                            prices_cache[normalized]['okx'] = self.to_float(item.get('last'))
        except Exception:
            pass
        
        try:
            # MEXC
            url = "https://contract.mexc.com/api/v1/contract/ticker"
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                if data.get('code') == 0:
                    for item in data.get('data', []):
                        symbol = item.get('symbol', '')
                        if symbol.endswith('_USDT'):
                            token_name = symbol[:-5]
                            normalized = self.normalize_token_name(token_name)
                            if normalized not in prices_cache:
                                prices_cache[normalized] = {}
                            prices_cache[normalized]['mexc'] = self.to_float(item.get('lastPrice'))
        except Exception:
            pass
        
        try:
            # Bitget
            url = "https://api.bitget.com/api/v2/mix/market/tickers?productType=USDT-FUTURES"
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                if data.get('code') == '00000':
                    for item in data.get('data', []):
                        symbol = item.get('symbol', '')
                        if symbol.endswith('USDT'):
                            token_name = symbol[:-4]
                            normalized = self.normalize_token_name(token_name)
                            if normalized not in prices_cache:
                                prices_cache[normalized] = {}
                            prices_cache[normalized]['bitget'] = self.to_float(item.get('lastPr'))
        except Exception:
            pass
        
        try:
            # BingX
            url = "https://open-api.bingx.com/openApi/swap/v2/quote/ticker"
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                if data.get('code') == 0:
                    for item in data.get('data', []):
                        symbol = item.get('symbol', '')
                        if symbol.endswith('-USDT'):
                            token_name = symbol[:-5]
                            normalized = self.normalize_token_name(token_name)
                            if normalized not in prices_cache:
                                prices_cache[normalized] = {}
                            prices_cache[normalized]['bingx'] = self.to_float(item.get('lastPrice'))
        except Exception:
            pass
        
        print(f"✓ {len(prices_cache)} токенов")
        return prices_cache

    def calculate_spread(self, dex_price, symbol):
        """Вычислить спред между DEX и биржевыми ценами (использует кэш)"""
        if not dex_price or dex_price <= 0:
            return None
        
        normalized = self.normalize_token_name(symbol.upper())
        exchange_prices_dict = self.exchange_prices_cache.get(normalized, {})
        
        if not exchange_prices_dict:
            return None
        
        exchange_prices = [
            price for price in exchange_prices_dict.values()
            if price and price > 0
        ]
        
        if not exchange_prices:
            return None
        
        median_cex = sorted(exchange_prices)[len(exchange_prices) // 2]
        if median_cex <= 0:
            return None
        
        ratio = max(dex_price / median_cex, median_cex / dex_price)
        spread_percent = (ratio - 1) * 100
        
        return spread_percent

    def check_spread(self, dex_price, symbol):
        """Проверить спред между DEX и биржевыми ценами (использует кэш)"""
        spread = self.calculate_spread(dex_price, symbol)
        if spread is None:
            return True
        
        if spread > self.MAX_SPREAD_PERCENT:
            print(f"  ⚠️ Спред {symbol}: {spread:.1f}% (DEX: {dex_price:.8f})")
        
        return spread <= self.MAX_SPREAD_PERCENT

    def should_skip_dex_search(self, name):
        if not name:
            return True
        normalized = ''.join(ch for ch in name if ch.isalnum())
        if len(normalized) < self.DEX_LOOKUP_MIN_SYMBOL_LENGTH:
            return True
        if normalized.isdigit():
            return True
        return False

    def build_okx_headers(self, request_timestamp=None):
        locale = os.getenv("OKX_LOCALE", "ru_RU")
        default_accept_language = f"en-US,en;q=0.9,{locale.split('_')[0]};q=0.8"

        headers = {
            "Accept": "application/json",
            "Accept-Language": default_accept_language,
            "Content-Type": "application/json",
            "Origin": "https://web3.okx.com",
            "Referer": "https://web3.okx.com/",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "app-type": "web",
            "platform": "web",
            "x-locale": locale,
            "x-utc": "1",
        }

        if request_timestamp is not None:
            headers["x-request-timestamp"] = str(request_timestamp)

        device_token = os.getenv("OKX_DEVICE_TOKEN")
        if device_token:
            headers["device-token"] = device_token
            headers["devid"] = device_token

        id_group = os.getenv("OKX_ID_GROUP")
        if id_group:
            headers["x-id-group"] = id_group

        fp_token = os.getenv("OKX_FP_TOKEN")
        if fp_token:
            headers["x-fptoken"] = fp_token

        fp_signature = os.getenv("OKX_FP_TOKEN_SIGNATURE") or os.getenv("OKX_FP_SIGNATURE")
        if fp_signature:
            headers["x-fptoken-signature"] = fp_signature

        site_info = os.getenv("OKX_SITE_INFO")
        if site_info:
            headers["x-site-info"] = site_info

        return headers

    def fetch_okx_metadata_candidates(self, keyword, normalized_targets):
        payload = {
            "keyword": keyword,
            "discoverSearchParam": {
                "pageNum": 1,
                "pageSize": 15,
            },
            "sources": self.OKX_SEARCH_SOURCES,
        }

        request_timestamp = int(time.time() * 1000)
        params = {"t": request_timestamp}
        headers = self.build_okx_headers(request_timestamp)

        try:
            response = requests.post(
                self.OKX_SEARCH_API,
                params=params,
                json=payload,
                headers=headers,
                timeout=15,
            )
            response.raise_for_status()
            data = response.json()
        except Exception as exc:
            print(f"⚠️ Не удалось получить данные OKX Web3 для {keyword}: {exc}")
            return []

        tokens = (data.get("data") or {}).get("tokens") or []
        candidates = []

        for token in tokens:
            symbol = (token.get("tokenSymbol") or "").upper().strip()
            name = (token.get("tokenName") or "").upper().strip()
            normalized_symbol = self.normalize_token_name(symbol) if symbol else ""
            normalized_name = self.normalize_token_name(name) if name else ""

            match_normalized = None
            if normalized_symbol and normalized_symbol in normalized_targets:
                match_normalized = normalized_symbol
            elif normalized_name and normalized_name in normalized_targets:
                match_normalized = normalized_name
            elif normalized_targets:
                continue
            else:
                match_normalized = normalized_symbol or normalized_name

            address = (token.get("tokenContractAddress") or "").strip()
            if not address:
                continue

            liquidity = self.to_float(token.get("liquidity"))
            volume = self.to_float(token.get("turnOver24H"))
            market_cap = self.to_float(token.get("marketCap"))
            dex_price = self.to_float(token.get("price"))

            chain = self.map_okx_chain(token.get("chainId"))
            description_name = token.get("tokenName") or token.get("tokenSymbol") or keyword
            description = f"{description_name} on {chain} (OKX Web3)"

            candidates.append((
                liquidity,
                volume,
                market_cap,
                {
                    "address": address,
                    "chain": chain,
                    "description": description,
                    "dex_price": dex_price,
                },
                match_normalized,
                symbol,
            ))

        return candidates

    def lookup_dex_metadata(self, search_names, allow_fetch=True, force_refresh=False):
        raw_names = [name for name in (search_names or []) if name]
        if not raw_names:
            return None, None

        normalized_targets = {self.normalize_token_name(name.upper()) for name in raw_names if name}
        normalized_targets = {name for name in normalized_targets if name}

        if not force_refresh:
            for normalized in normalized_targets:
                metadata = self.dex_token_metadata.get(normalized)
                if metadata:
                    return metadata, normalized

                if normalized in self.dex_lookup_cache:
                    cached = self.dex_lookup_cache[normalized]
                    if cached:
                        return cached, normalized
        else:
            for normalized in normalized_targets:
                if normalized in self.dex_lookup_cache:
                    cached = self.dex_lookup_cache[normalized]
                    if cached:
                        return cached, normalized

        candidate_names = [name for name in raw_names if not self.should_skip_dex_search(name)]
        if not candidate_names:
            self.dex_lookup_skipped_count += 1
            return None, None

        if not allow_fetch:
            return None, None

        for idx, name in enumerate(candidate_names):
            normalized = self.normalize_token_name(name.upper())
            if not normalized:
                continue

            cached_metadata = self.dex_lookup_cache.get(normalized)
            if cached_metadata:
                return cached_metadata, normalized

            if self.dex_lookup_attempts >= self.DEX_LOOKUP_MAX_PER_RUN:
                self.dex_lookup_limit_hit = True
                break

            candidates = self.fetch_okx_metadata_candidates(name, normalized_targets)
            self.dex_lookup_attempts += 1

            if self.dex_lookup_attempts % 25 == 0:
                print(f"  🔗 Выполнено {self.dex_lookup_attempts} OKX запросов...")

            if self.DEX_LOOKUP_DELAY and idx < len(candidate_names) - 1:
                time.sleep(self.DEX_LOOKUP_DELAY)

            if not candidates:
                self.dex_lookup_cache[normalized] = None
                continue

            # Для каждого кандидата вычисляем спред и выбираем с минимальным спредом
            candidates_with_spread = []
            for candidate in candidates:
                metadata = candidate[3]
                symbol = candidate[5] if len(candidate) > 5 else name
                dex_price = metadata.get("dex_price")
                
                if not dex_price or dex_price <= 0:
                    continue
                
                spread = self.calculate_spread(dex_price, symbol)
                if spread is None:
                    # Если нет CEX цены, пропускаем
                    continue
                
                candidates_with_spread.append((spread, candidate))
            
            if not candidates_with_spread:
                # Нет валидных кандидатов с ценами
                self.dex_lookup_cache[normalized] = None
                continue
            
            # Выбираем кандидата с минимальным спредом
            best_candidate = min(candidates_with_spread, key=lambda item: item[0])
            best_spread, best_candidate_data = best_candidate
            
            # Проверяем, что спред <= 25%
            if best_spread > self.MAX_SPREAD_PERCENT:
                print(f"  ⚠️ {name}: минимальный спред {best_spread:.1f}% > {self.MAX_SPREAD_PERCENT}%, контракт не найден")
                self.dex_lookup_cache[normalized] = None
                continue
            
            metadata = best_candidate_data[3]
            matched_normalized = best_candidate_data[4] or normalized
            symbol = best_candidate_data[5] if len(best_candidate_data) > 5 else name
            
            if best_spread > 5.0:  # Показываем предупреждение если спред > 5%
                print(f"  ℹ️ {name}: выбран контракт со спредом {best_spread:.1f}%")

            self.dex_lookup_cache[matched_normalized] = metadata
            for other_norm in normalized_targets:
                self.dex_lookup_cache[other_norm] = metadata

            return metadata, matched_normalized

        return None, None
    
    def load_file_tokens(self):
        """Загрузить токены из файла и создать маппинг"""
        try:
            # Проверяем что файл существует и не пустой
            if not os.path.exists(self.target_file) or os.path.getsize(self.target_file) == 0:
                print(f"📝 Файл {self.target_file} пустой или не существует")
                return set(), set(), 0
            
            with open(self.target_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
                tokens = data.get('tokens', [])
            
            # Создаем множество всех нормализованных имен токенов
            file_tokens_normalized = set()
            file_tokens_raw = set()
            
            for token in tokens:
                base_name = token.get('name', '').upper().strip()
                if base_name:
                    file_tokens_raw.add(base_name)
                    file_tokens_normalized.add(self.normalize_token_name(base_name))
                
                # Также добавляем все поля бирж
                for exchange in ['mexc', 'binance', 'bybit', 'okx', 'bitget', 'bingx']:
                    exchange_token = token.get(exchange, '').strip().upper()
                    if exchange_token:
                        file_tokens_raw.add(exchange_token)
                        file_tokens_normalized.add(self.normalize_token_name(exchange_token))
            
            return file_tokens_normalized, file_tokens_raw, len(tokens)
        
        except FileNotFoundError:
            print(f"\n⚠️ Файл {self.target_file} не найден!")
            return set(), set(), 0
        except Exception as e:
            print(f"\n❌ Ошибка при чтении файла: {e}")
            return set(), set(), 0
    
    def find_new_and_updated_futures(self):
        """Найти новые фьючерсы и обновления для существующих"""
        print("\n📋 Сравниваю с файлом...")
        
        online_futures, stats = self.fetch_all_futures_online()
        self.online_futures = online_futures
        
        # Загружаем существующие токены
        try:
            if os.path.exists(self.target_file) and os.path.getsize(self.target_file) > 0:
                with open(self.target_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    existing_tokens = data.get('tokens', [])
            else:
                existing_tokens = []
        except:
            existing_tokens = []
        
        # Создаем маппинг существующих токенов (нормализованное имя -> токен)
        existing_map = {}
        for token in existing_tokens:
            base_name = token.get('name', '').upper()
            if base_name:
                normalized = self.normalize_token_name(base_name)
                existing_map[normalized] = token

                address = (token.get('address') or '').strip()
                chain = token.get('chain')
                description = token.get('description')

                if address and address.upper() != 'FUTURES':
                    metadata = {
                        "address": address,
                        "chain": chain,
                        "description": description,
                    }
                    self.dex_token_metadata.setdefault(normalized, metadata)

                    for exchange in ['mexc', 'binance', 'bybit', 'okx', 'bitget', 'bingx']:
                        exch_symbol = (token.get(exchange) or '').strip().upper()
                        if exch_symbol:
                            exch_normalized = self.normalize_token_name(exch_symbol)
                            if exch_normalized:
                                self.dex_token_metadata.setdefault(exch_normalized, metadata)
        
        # Создаем полный список онлайн токенов с биржами
        online_tokens_map = {}  # {normalized_name: {exchange: real_name}}
        
        for exchange, tokens in online_futures.items():
            for token_name in tokens.keys():
                token_upper = token_name.upper()
                normalized = self.normalize_token_name(token_upper)
                
                if normalized not in online_tokens_map:
                    online_tokens_map[normalized] = {}
                
                online_tokens_map[normalized][exchange] = token_name
        
        new_tokens = []
        updated_tokens = []
        dex_only_updates = []
        
        # Проверяем каждый онлайн токен
        for normalized_name, exchanges_dict in online_tokens_map.items():
            if normalized_name in existing_map:
                # Токен существует - проверяем нужно ли обновить
                existing_token = existing_map[normalized_name]
                needs_update = False
                
                for exchange in ['mexc', 'binance', 'bybit', 'okx', 'bitget', 'bingx']:
                    if exchange in exchanges_dict:
                        # Токен есть на этой бирже онлайн
                        if not existing_token.get(exchange):
                            # Но в файле этой биржи нет - нужно добавить
                            needs_update = True
                            break
                
                if needs_update:
                    updated_tokens.append((normalized_name, exchanges_dict))
            else:
                # Новый токен
                new_tokens.append((normalized_name, exchanges_dict))
        
        new_set = {name for name, _ in new_tokens}
        updated_set = {name for name, _ in updated_tokens}

        # Ищем токены, где нужно только обновить DEX контракт
        # НЕ делаем запросы здесь - они будут сделаны в update_tokens_file с приоритетом для новых токенов
        for token in existing_tokens:
            base_name = (token.get('name') or '').upper().strip()
            if not base_name:
                continue

            normalized_name = self.normalize_token_name(base_name)
            if normalized_name in new_set or normalized_name in updated_set:
                continue

            address = (token.get('address') or '').strip()
            if address and address.upper() != 'FUTURES':
                continue

            exchanges_dict = online_tokens_map.get(normalized_name)
            if not exchanges_dict:
                continue

            # Просто добавляем в список для последующей обработки
            dex_only_updates.append((normalized_name, exchanges_dict))

        return new_tokens, updated_tokens, dex_only_updates, existing_tokens, stats, online_tokens_map
    
    def create_token_entry_from_dict(self, token_name, exchanges_dict):
        """Создать запись токена из словаря бирж"""
        token_entry = {
            "name": token_name
        }
        
        exchanges_list = []
        
        # Для каждой биржи используем реальное имя из exchanges_dict
        for exch in ['mexc', 'binance', 'bybit', 'okx', 'bitget', 'bingx']:
            if exch in exchanges_dict:
                token_entry[exch] = exchanges_dict[exch]
                exchanges_list.append(exch.capitalize())
        
        # Добавляем address и chain после полей бирж
        token_entry["address"] = "FUTURES"
        token_entry["chain"] = "FUTURES"
        
        exchanges_str = ', '.join(exchanges_list)
        token_entry["description"] = f"Futures on {len(exchanges_list)} exchanges: {exchanges_str}"
        
        self.apply_dex_metadata(token_entry, exchanges_dict)
        return token_entry

    def apply_dex_metadata(self, token_entry, exchanges_dict=None, force_refresh=False):
        base_name = (token_entry.get("name") or "").upper().strip()
        search_names = {base_name} if base_name else set()

        if exchanges_dict:
            for exch_symbol in exchanges_dict.values():
                if exch_symbol:
                    search_names.add(exch_symbol.upper())

        allow_fetch = not self.dex_lookup_limit_hit
        metadata, normalized = self.lookup_dex_metadata(
            search_names,
            allow_fetch=allow_fetch,
            force_refresh=force_refresh,
        )

        if metadata and normalized:
            token_entry["address"] = metadata.get("address", "FUTURES")
            chain = metadata.get("chain")
            if chain:
                token_entry["chain"] = chain
            description = metadata.get("description")
            if description:
                token_entry.setdefault("description", description)
            self.dex_token_metadata[normalized] = metadata
            for name in search_names:
                norm = self.normalize_token_name(name)
                if norm:
                    self.dex_token_metadata[norm] = metadata
        else:
            token_entry.setdefault("address", "FUTURES")
            token_entry.setdefault("chain", "FUTURES")
    
    def update_tokens_file(self, new_tokens, updated_tokens, dex_only_updates, existing_tokens, online_tokens_map, update_existing=True):
        """Обновить файл с токенами - добавить новые и обновить существующие
        
        Args:
            update_existing: Если False - не обновлять DEX контракты существующих токенов, только новые
        """
        self.last_dex_updates_count = 0
        try:
            # Создаем маппинг существующих токенов
            existing_map = {}
            for token in existing_tokens:
                base_name = token.get('name', '').upper()
                if base_name:
                    normalized = self.normalize_token_name(base_name)
                    existing_map[normalized] = token
            
            dex_updated_symbols = set()

            # ПРИОРИТЕТ 1: Добавляем новые токены (они важнее всего)
            for idx, (normalized_name, exchanges_dict) in enumerate(new_tokens):
                if self.dex_lookup_limit_hit:
                    remaining = len(new_tokens) - idx
                    print(f"  ⚠️ Лимит запросов достигнут, {remaining} новых токенов не обработано")
                    break
                token_entry = self.create_token_entry_from_dict(normalized_name, exchanges_dict)
                existing_tokens.append(token_entry)
                address = (token_entry.get("address") or "").upper()
                if address and address != "FUTURES":
                    dex_updated_symbols.add(normalized_name)
            
            # ПРИОРИТЕТ 2: Обновляем существующие токены
            for normalized_name, exchanges_dict in updated_tokens:
                if normalized_name in existing_map:
                    token = existing_map[normalized_name]
                    
                    # Всегда добавляем недостающие биржи (независимо от update_existing)
                    for exchange in ['mexc', 'binance', 'bybit', 'okx', 'bitget', 'bingx']:
                        if exchange in exchanges_dict and not token.get(exchange):
                            # Добавляем биржу
                            token[exchange] = exchanges_dict[exchange]
                    
                    # Обновляем описание
                    exchanges_list = []
                    for exch in ['mexc', 'binance', 'bybit', 'okx', 'bitget', 'bingx']:
                        if token.get(exch):
                            exchanges_list.append(exch.capitalize())
                    
                    exchanges_str = ', '.join(exchanges_list)
                    token['description'] = f"Futures on {len(exchanges_list)} exchanges: {exchanges_str}"

                    # Обновляем DEX контракты только если update_existing=True
                    if update_existing:
                        if self.dex_lookup_limit_hit:
                            break
                        before_address = token.get("address")
                        before_chain = token.get("chain")
                        self.apply_dex_metadata(token, exchanges_dict, force_refresh=True)
                        if token.get("address") != before_address or token.get("chain") != before_chain:
                            dex_updated_symbols.add(normalized_name)

            # ПРИОРИТЕТ 3: Применяем DEX обновления для существующих токенов без контрактов
            # Только если update_existing=True
            if update_existing:
                for normalized_name, exchanges_dict in dex_only_updates:
                    if self.dex_lookup_limit_hit:
                        break
                    token = existing_map.get(normalized_name)
                    if not token:
                        continue
                    before_address = token.get("address")
                    before_chain = token.get("chain")
                    self.apply_dex_metadata(token, exchanges_dict, force_refresh=True)
                    if token.get("address") != before_address or token.get("chain") != before_chain:
                        dex_updated_symbols.add(normalized_name)
            
            # Сортируем по имени
            existing_tokens.sort(key=lambda x: (x.get('name') or '').upper())
            
            # Сохраняем
            data = {'tokens': existing_tokens}
            with open(self.target_file, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2, ensure_ascii=False)

            self.last_dex_updates_count = len(dex_updated_symbols)
            
            return True
        except Exception as e:
            print(f"\n❌ Ошибка при сохранении файла: {e}")
            import traceback
            traceback.print_exc()
            return False
    
    def print_results(self, new_tokens, updated_tokens, dex_only_updates, file_count, stats, update_existing=True):
        """Вывести результаты"""
        print("\n" + "="*80)
        print("📊 РЕЗУЛЬТАТЫ ПРОВЕРКИ")
        print("="*80)
        
        print(f"\nФьючерсов в файле: {file_count}")
        print(f"Всего фьючерсов онлайн: {sum(stats.values())}")
        print("\nСтатистика по биржам:")
        for exchange, count in stats.items():
            print(f"  {exchange}: {count} токенов")
        
        has_changes = False
        
        if new_tokens:
            has_changes = True
            print(f"\n🆕 НОВЫЕ ФЬЮЧЕРСЫ: {len(new_tokens)}")
            print("="*80)
            
            for i, (token, exchanges_dict) in enumerate(new_tokens, 1):
                exchanges_str = ', '.join([ex.capitalize() for ex in exchanges_dict.keys()])
                print(f"{i}. {token}")
                print(f"   Биржи: {exchanges_str} ({len(exchanges_dict)} бирж)")
        
        if updated_tokens:
            has_changes = True
            print(f"\n🔄 ОБНОВЛЕНИЯ ДЛЯ СУЩЕСТВУЮЩИХ: {len(updated_tokens)}")
            print("="*80)
            if not update_existing:
                print("   (DEX контракты не будут обновляться)")
            print()
            
            for i, (token, exchanges_dict) in enumerate(updated_tokens, 1):
                exchanges_str = ', '.join([ex.capitalize() for ex in exchanges_dict.keys()])
                print(f"{i}. {token}")
                print(f"   Появился на биржах: {exchanges_str}")
        
        # Показываем dex_only_updates только если update_existing=True
        if dex_only_updates and update_existing:
            has_changes = True
            print(f"\n🔗 ТОКЕНЫ ДЛЯ ПРОВЕРКИ DEX КОНТРАКТОВ: {len(dex_only_updates)}")
            print("="*80)
            print("   (токены с FUTURES, которые будут проверены на наличие DEX контрактов)")
            print()

            for i, (token, exchanges_dict) in enumerate(dex_only_updates, 1):
                print(f"{i}. {token}")

        if self.dex_lookup_limit_hit:
            print("\n⚠️ Достигнут лимит запросов к OKX Web3 на этот запуск, повторите запуск для оставшихся токенов.")

        if self.dex_lookup_skipped_count:
            print(f"\nℹ️ Пропущено {self.dex_lookup_skipped_count} DEX запросов (слишком короткое или числовое имя токена).")

        if self.dex_lookup_attempts:
            print(f"\nℹ️ Выполнено {self.dex_lookup_attempts} запросов к OKX Web3.")

        if not has_changes:
            print("\n✅ Все фьючерсы актуальны!")
            print("="*80)
        else:
            print("\n" + "="*80)
        
        return has_changes
    
    def ask_confirmation(self):
        """Спросить пользователя"""
        print("\n❓ Применить изменения (новые фьючерсы, обновления и DEX контракты)? (да/нет): ", end="")
        response = input().strip().lower()
        return response in ['да', 'yes', 'y', 'д']
    
    def ask_update_existing(self):
        """Спросить, нужно ли обновлять контракты существующих токенов"""
        print("\n❓ Обновлять DEX контракты существующих токенов?")
        print("   (если 'нет' - будут обработаны только новые токены, которых нет в JSON)")
        print("   (да/нет, по умолчанию 'нет'): ", end="")
        response = input().strip().lower()
        return response in ['да', 'yes', 'y', 'д']
    
    def run(self):
        """Запустить проверку и обновление"""
        print("="*80)
        print("🔍 ПРОВЕРКА И ОБНОВЛЕНИЕ ФЬЮЧЕРСОВ")
        print("="*80)
        
        # Проверяем наличие файла
        if not os.path.exists(self.target_file):
            print(f"\n⚠️ Файл {self.target_file} не найден!")
            print("Файл будет создан при добавлении токенов.")
        
        # Спрашиваем, обновлять ли существующие токены
        update_existing = self.ask_update_existing()
        
        # Загружаем все цены с бирж пакетно (один раз для всех токенов)
        self.exchange_prices_cache = self.fetch_all_exchange_prices()
        print()
        
        # Находим новые и обновленные токены
        self.dex_lookup_attempts = 0
        self.dex_lookup_limit_hit = False
        self.dex_lookup_skipped_count = 0
        self.dex_lookup_cache = {}
        result = self.find_new_and_updated_futures()
        new_tokens, updated_tokens, dex_only_updates, existing_tokens, stats, online_tokens_map = result
        file_count = len(existing_tokens)
        
        # Выводим результаты
        has_changes = self.print_results(new_tokens, updated_tokens, dex_only_updates, file_count, stats, update_existing=update_existing)
        
        # Показываем информацию о режиме обновления
        if not update_existing:
            print(f"\nℹ️ Режим: обновление DEX контрактов существующих токенов ОТКЛЮЧЕНО")
            print(f"   Будут обработаны только новые токены (которых нет в JSON)")
        
        # Если есть изменения - спрашиваем
        if has_changes:
            if self.ask_confirmation():
                if self.update_tokens_file(new_tokens, updated_tokens, dex_only_updates, existing_tokens, online_tokens_map, update_existing=update_existing):
                    summary_parts = []
                    if new_tokens:
                        summary_parts.append(f"добавлено {len(new_tokens)} новых токенов")
                    if updated_tokens:
                        summary_parts.append(f"обновлено биржи для {len(updated_tokens)} существующих токенов")
                        if not update_existing:
                            summary_parts[-1] += " (DEX контракты не обновлялись)"
                    if self.last_dex_updates_count:
                        summary_parts.append(f"обновлено {self.last_dex_updates_count} DEX контрактов")

                    if summary_parts:
                        print("\n✅ " + ", ".join(summary_parts))
                    else:
                        print("\n✅ Изменения применены")

                    if self.dex_lookup_limit_hit:
                        print("⚠️ Достигнут лимит запросов к OKX Web3, повторите запуск для остальных токенов.")
                else:
                    print("\n❌ Ошибка при обновлении файла")
            else:
                print("\n❌ Изменения не применены")
        
        print("\n" + "="*80)
        print("✓ Проверка завершена")
        print("="*80)


def main():
    """Основная функция"""
    checker = FuturesChecker()
    checker.run()


if __name__ == "__main__":
    main()


