"""
============================================================
BOT-TREE v2 — Hybrid Grid + Trend, Multi-Asset, Bitget UTA v3
============================================================
Single file. Hanya butuh .env. Tidak import file lain.

Yang digabung:
  - indikator.py  : klasifikasi tren, swing, ADX, EMA, RSI, ATR, grid builder
  - penyaring.py  : filter likuiditas, RWA, volume, ranking
  - BitgetClient  : UTA v3 signing, paptrading:1 header
  - Runner        : regime detection, grid long/short/netral, emergency halt

Usage:
  python Bot-Tree_v2.py --test                # test koneksi
  python Bot-Tree_v2.py --scan                # scan + rank universe
  python Bot-Tree_v2.py --once --dry-run      # 1 siklus tanpa order
  python Bot-Tree_v2.py --once --demo         # 1 siklus ke demo
  python Bot-Tree_v2.py --loop --demo         # loop ke demo
  python Bot-Tree_v2.py --status              # lihat state + posisi
  python Bot-Tree_v2.py --close-all --demo    # flatten semua
  python Bot-Tree_v2.py --reset               # reset state
"""
import argparse
import base64
import hashlib
import hmac
import json
import math
import os
import random
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import requests

# ═══════════════════════════════════════════════════════════════
# LOAD .env
# ═══════════════════════════════════════════════════════════════
_ENV = Path('.env')
if _ENV.exists():
    for _line in _ENV.read_text(encoding='utf-8').splitlines():
        _line = _line.strip()
        if not _line or _line.startswith('#') or '=' not in _line:
            continue
        _k, _v = _line.split('=', 1)
        _k = _k.strip()
        _v = _v.strip().strip('"').strip("'")
        if _k and _k not in os.environ:
            os.environ[_k] = _v


def _env(*names, default=None):
    for n in names:
        v = os.getenv(n)
        if v is not None and v != '':
            return v
    return default


def _envf(name, default):
    try:
        return float(_env(name, default=str(default)))
    except (TypeError, ValueError):
        return float(default)


def _envi(name, default):
    try:
        return int(_env(name, default=str(default)))
    except (TypeError, ValueError):
        return int(default)


def _envb(name, default):
    v = str(_env(name, default='true' if default else 'false')).lower()
    return v in ('1', 'true', 'yes', 'on')


# ═══════════════════════════════════════════════════════════════
# CONFIG
# ═══════════════════════════════════════════════════════════════
MODE = _env('MODE', default='demo').lower()
if MODE not in ('demo', 'live'):
    raise SystemExit("MODE harus 'demo' atau 'live'")

CFG = {
    # Mode & kredensial
    'mode': MODE,
    'base_url': 'https://api.bitget.com',
    'api_key':    _env('BITGET_DEMO_KEY', 'BITGET_API_KEY', default='') if MODE == 'demo' else _env('BITGET_API_KEY', default=''),
    'secret':     _env('BITGET_DEMO_SECRET', 'BITGET_SECRET_KEY', 'BITGET_API_SECRET', default='') if MODE == 'demo' else _env('BITGET_SECRET_KEY', 'BITGET_API_SECRET', default=''),
    'passphrase': _env('BITGET_DEMO_PASS', 'BITGET_PASSPHRASE', default='') if MODE == 'demo' else _env('BITGET_PASSPHRASE', default=''),

    # Modal & leverage (tidak ada guard)
    'capital_usdt': _envf('MODAL', 40),
    'leverage': _envi('LEVERAGE', 20),
    'margin_mode': _env('MARGIN_MODE', default='crossed'),

    # Fee
    'maker_bps': _envf('MAKER_BPS', 2),
    'taker_bps': _envf('TAKER_BPS', 6),
    'slippage_bps': _envf('SLIPPAGE_BPS', 3),

    # Timeframe & data
    'granularity': _env('GRANULARITY', default='15m'),
    'candle_limit': _envi('CANDLE_LIMIT', 800),
    'poll_interval_sec': _envi('POLL_INTERVAL', 60),
    'rescan_after_bars': _envi('RESCAN_AFTER_BARS', 8),

    # Screener
    'min_vol24_usdt': _envf('MIN_VOL24_USDT', 50_000_000),
    'max_spread_bps': _envf('MAX_SPREAD_BPS', 5),
    'min_atr_pct': _envf('MIN_ATR_PCT', 0.0084),  # 2 × roundtrip × 1.5
    'max_atr_pct': _envf('MAX_ATR_PCT', 3.0),
    'screener_max_symbols': _envi('SCREENER_MAX_SYMBOLS', 1),
    'screener_blacklist': _env('SCREENER_BLACKLIST', default='').split(','),
    'penyaring_vol_min_usdt': _envf('PENYARING_VOL_MIN_USDT', 50_000_000),
    'penyaring_top_volume': _envi('PENYARING_TOP_VOLUME', 20),
    'jumlah_per_sisi': _envi('JUMLAH_PER_SISI', 1),
    'exclude_rwa': _envb('EXCLUDE_RWA', True),
    'ubah_ideal_skor': _envf('UBAH_IDEAL_SKOR', 10),
    'ubah_maks_skor': _envf('UBAH_MAKS_SKOR', 30),
    'watchlist': _env('WATCHLIST', default='').split(','),

    # Indikator
    'struct_pivot_w': _envi('STRUCT_PIVOT_W', 4),
    'ema_fast': _envi('EMA_FAST', 20),
    'ema_slow': _envi('EMA_SLOW', 50),
    'ema_macro': _envi('EMA_MACRO', 200),
    'atr_period': _envi('ATR_PERIOD', 14),
    'adx_period': _envi('ADX_PERIOD', 14),
    'adx_trend_min': _envf('ADX_TREND_MIN', 25),
    'adx_sideways_max': _envf('ADX_SIDEWAYS_MAX', 20),
    'rsi_period': _envi('RSI_PERIOD', 14),

    # Grid (indikator.py params)
    'grid_spacing_atr': _envf('GRID_SPACING_ATR', 2.0),
    'grid_max_levels': _envi('GRID_MAX_LEVELS', 8),
    'near_atr_mult': _envf('NEAR_ATR_MULT', 3.0),
    'range_min_atr': _envf('RANGE_MIN_ATR', 1.5),
    'qty_per_grid_pct': _envf('GRID_QTY_PCT', 0.04),
    'max_inventory_pct': _envf('GRID_MAX_INV', 0.40),

    # Sideways
    'sideways_enabled': _envb('SIDEWAYS_ENABLED', True),
    'sideways_lookback': _envi('SIDEWAYS_LOOKBACK', 200),
    'sideways_min_swings': _envi('SIDEWAYS_MIN_SWINGS', 2),
    'sideways_range_min_atr': _envf('SIDEWAYS_RANGE_MIN_ATR', 1.0),

    # Extreme
    'extreme_body_atr': _envf('EXTREME_BODY_ATR', 3.0),
    'score_min': _envf('SCORE_MIN', 50),

    # Trend module
    'atr_stop_mult': _envf('ATR_STOP_MULT', 2.5),
    'trail_atr_mult': _envf('TRAIL_ATR_MULT', 3.0),
    'risk_per_trade': _envf('RISK_PER_TRADE', 0.008),

    # Emergency halt
    'emergency_single_bar_pct': _envf('EMERGENCY_SINGLE_BAR_PCT', 0.20),
    'emergency_use_adaptive': _envb('EMERGENCY_USE_ADAPTIVE', True),
    'emergency_atr_mult': _envf('EMERGENCY_ATR_MULT', 10),
    'emergency_near_liq_dist': _envf('EMERGENCY_NEAR_LIQ_DIST', 0.05),
    'emergency_halt_after': _envb('EMERGENCY_HALT_AFTER', True),

    # Risk
    'max_total_dd': _envf('MAX_DD', 0.20),

    # Feed
    'feed_stale_sec': _envf('FEED_STALE_SEC', 60),
    'http_max_retries': _envi('HTTP_MAX_RETRIES', 4),
    'http_backoff_base_sec': _envf('HTTP_BACKOFF_BASE_SEC', 0.5),
    'http_backoff_max_sec': _envf('HTTP_BACKOFF_MAX_SEC', 16.0),

    # Telegram
    'telegram_token': _env('TELEGRAM_TOKEN', default=''),
    'telegram_chat_id': _env('TELEGRAM_CHAT_ID', default=''),
}

STATE_FILE = Path('bot_state.json')
JOURNAL_FILE = Path('bot_journal.jsonl')


def granularity_to_seconds(granularity: str) -> int:
    g = str(granularity or '15m').strip()
    if not g:
        return 900
    unit = g[-1]
    try:
        val = int(g[:-1])
    except ValueError:
        return 900
    mult = {'s': 1, 'm': 60, 'h': 3600, 'H': 3600, 'd': 86400, 'D': 86400}.get(unit, 60)
    return val * mult


def log_journal(event):
    try:
        line = json.dumps({'ts': datetime.now().isoformat(), **event}, default=str)
        with JOURNAL_FILE.open('a', encoding='utf-8') as f:
            f.write(line + '\n')
    except Exception:
        pass


def telegram_alert(msg, level='INFO'):
    if not (CFG['telegram_token'] and CFG['telegram_chat_id']):
        return
    emoji = {'INFO': 'ℹ️', 'WARN': '⚠️', 'CRIT': '🚨', 'OK': '✅'}.get(level, 'ℹ️')
    try:
        url = f"https://api.telegram.org/bot{CFG['telegram_token']}/sendMessage"
        requests.post(url, json={
            'chat_id': CFG['telegram_chat_id'],
            'text': f'{emoji} {msg}',
        }, timeout=5)
    except Exception:
        pass


# ═══════════════════════════════════════════════════════════════
# BITGET UTA v3 CLIENT
# ═══════════════════════════════════════════════════════════════
class BitgetClient:
    def __init__(self, cfg):
        self.cfg = cfg
        self.demo = cfg['mode'] == 'demo'
        self.session = requests.Session()
        self.telemetry = {
            'total_requests': 0, 'retry_count': 0,
            'last_latency_ms': 0.0, 'max_latency_ms': 0.0,
            'consec_errors': 0, 'last_error': None,
        }

    def _sign(self, ts, method, path, query='', body=''):
        msg = ts + method.upper() + path + ('?' + query if query else '') + body
        mac = hmac.new(self.cfg['secret'].encode(), msg.encode(), hashlib.sha256)
        return base64.b64encode(mac.digest()).decode()

    def _sleep_backoff(self, attempt, reason, path):
        base = self.cfg['http_backoff_base_sec']
        cap = self.cfg['http_backoff_max_sec']
        delay = min(cap, base * (2 ** attempt)) + random.uniform(0, 0.3)
        self.telemetry['retry_count'] += 1
        time.sleep(delay)

    def _request(self, method, path, params=None, body=None, retryable=True):
        query = '&'.join(f'{k}={v}' for k, v in (params or {}).items())
        body_str = json.dumps(body, separators=(',', ':')) if body else ''
        url = self.cfg['base_url'] + path + ('?' + query if query else '')
        max_retries = self.cfg['http_max_retries'] if retryable else 0
        last_exc = None

        for attempt in range(max_retries + 1):
            ts = str(int(time.time() * 1000))
            headers = {
                'ACCESS-KEY': self.cfg['api_key'],
                'ACCESS-SIGN': self._sign(ts, method, path, query, body_str),
                'ACCESS-TIMESTAMP': ts,
                'ACCESS-PASSPHRASE': self.cfg['passphrase'],
                'Content-Type': 'application/json',
                'locale': 'en-US',
            }
            if self.demo:
                headers['paptrading'] = '1'

            self.telemetry['total_requests'] += 1
            t0 = time.perf_counter()

            try:
                if method.upper() == 'GET':
                    r = self.session.get(url, headers=headers, timeout=15)
                else:
                    r = self.session.post(url, headers=headers, data=body_str, timeout=15)
            except requests.RequestException as e:
                lat = (time.perf_counter() - t0) * 1000
                self.telemetry['last_latency_ms'] = round(lat, 1)
                self.telemetry['max_latency_ms'] = max(self.telemetry['max_latency_ms'], lat)
                last_exc = RuntimeError(f'Network: {e}')
                if attempt < max_retries:
                    self._sleep_backoff(attempt, str(e), path)
                    continue
                self.telemetry['consec_errors'] += 1
                raise last_exc

            lat = (time.perf_counter() - t0) * 1000
            self.telemetry['last_latency_ms'] = round(lat, 1)
            self.telemetry['max_latency_ms'] = max(self.telemetry['max_latency_ms'], lat)

            if r.status_code in (429, 500, 502, 503, 504):
                last_exc = RuntimeError(f'HTTP {r.status_code}')
                if attempt < max_retries:
                    self._sleep_backoff(attempt, f'HTTP {r.status_code}', path)
                    continue
                self.telemetry['consec_errors'] += 1
                raise last_exc

            try:
                data = r.json()
            except ValueError:
                raise RuntimeError(f'HTTP {r.status_code}: bukan JSON')

            if r.status_code != 200 or str(data.get('code')) != '00000':
                msg = data.get('msg', r.text[:150]) if isinstance(data, dict) else r.text[:150]
                err = RuntimeError(f'API {data.get("code", "?")}: {msg}')
                if str(data.get('code')) in ('40014', '429', '50000', '50001') and attempt < max_retries:
                    self._sleep_backoff(attempt, f'API {data.get("code")}', path)
                    continue
                if str(data.get('code')) in ('40014', '429', '50000', '50001'):
                    self.telemetry['consec_errors'] += 1
                else:
                    self.telemetry['consec_errors'] = 0
                raise err

            self.telemetry['consec_errors'] = 0
            return data.get('data')

        if last_exc:
            raise last_exc
        return None

    # Market
    def get_instruments(self):
        return self._request('GET', '/api/v3/market/instruments',
                             {'category': 'USDT-FUTURES'}) or []

    def get_ticker(self, symbol):
        d = self._request('GET', '/api/v3/market/tickers',
                          {'category': 'USDT-FUTURES', 'symbol': symbol})
        return d[0] if d else None

    def get_tickers_all(self):
        return self._request('GET', '/api/v3/market/tickers',
                             {'category': 'USDT-FUTURES'}) or []

    def get_candles(self, symbol, granularity=None, limit=None):
        gran = granularity or self.cfg['granularity']
        lim = limit or self.cfg['candle_limit']
        d = self._request('GET', '/api/v3/market/candles', {
            'category': 'USDT-FUTURES', 'symbol': symbol,
            'granularity': gran, 'limit': str(lim),
        }) or []
        return list(reversed(d))

    # Account
    def get_balance(self):
        d = self._request('GET', '/api/v3/account/accounts',
                          {'category': 'USDT-FUTURES'})
        if not d:
            return {}
        items = d if isinstance(d, list) else [d]
        result = {}
        for it in items:
            if not isinstance(it, dict):
                continue
            coin = it.get('marginCoin') or it.get('coin')
            if not coin:
                continue
            total = float(it.get('available', 0) or 0) + float(it.get('frozen', 0) or 0)
            if total > 0:
                result[coin] = total
        return result

    def get_positions(self, symbol=None):
        params = {'category': 'USDT-FUTURES'}
        if symbol:
            params['symbol'] = symbol
        return self._request('GET', '/api/v3/position/current-position', params) or []

    def get_open_orders(self, symbol=None):
        params = {'category': 'USDT-FUTURES'}
        if symbol:
            params['symbol'] = symbol
        return self._request('GET', '/api/v3/trade/unfilled-orders', params) or []

    def get_history_orders(self, symbol=None, limit=50):
        params = {'category': 'USDT-FUTURES', 'limit': str(limit)}
        if symbol:
            params['symbol'] = symbol
        try:
            return self._request('GET', '/api/v3/trade/history-orders', params) 
   or []
        except Exception:
            return []

    def set_leverage(self, symbol, leverage):
        return self._request('POST', '/api/v3/account/set-leverage', body={
            'category': 'USDT-FUTURES', 'symbol': symbol, 'leverage': str(leverage),
        })

    def set_margin_mode(self, symbol, mode='crossed'):
        return self._request('POST', '/api/v3/account/set-margin-mode', body={
            'category': 'USDT-FUTURES', 'symbol': symbol, 'marginMode': mode,
        })

    def place_order(self, symbol, side, pos_side, order_type, qty,
                    price=None, tif='gtc', reduce_only=False, client_oid=None):
        body = {
            'category': 'USDT-FUTURES', 'symbol': symbol,
            'qty': str(qty), 'side': side, 'posSide': pos_side,
            'orderType': order_type, 'timeInForce': tif,
            'reduceOnly': 'yes' if reduce_only else 'no',
        }
        if price is not None:
            body['price'] = str(price)
        if client_oid:
            body['clientOid'] = client_oid
        return self._request('POST', '/api/v3/trade/place-order', body=body, retryable=False)

    def cancel_all(self, symbol):
        try:
            return self._request('POST', '/api/v3/trade/cancel-symbol-order',
                                 body={'category': 'USDT-FUTURES', 'symbol': symbol})
        except RuntimeError:
            for o in self.get_open_orders(symbol):
                try:
                    self._request('POST', '/api/v3/trade/cancel-order', body={
                        'category': 'USDT-FUTURES', 'symbol': symbol,
                        'orderId': o.get('orderId'),
                    })
                except RuntimeError:
                    pass

    def close_position(self, symbol, pos_side):
        qty = 0.0
        for p in self.get_positions(symbol):
            if p.get('symbol') != symbol:
                continue
            hs = (p.get('holdSide') or p.get('posSide') or '').lower()
            if hs != pos_side:
                continue
            qty = abs(float(p.get('total', 0) or p.get('available', 0) or 0))
            break
        if qty <= 0:
            return None
        side = 'sell' if pos_side == 'long' else 'buy'
        return self.place_order(symbol, side, pos_side, 'market', qty, reduce_only=True)


# ═══════════════════════════════════════════════════════════════
# INDICATORS
# ═══════════════════════════════════════════════════════════════
TREN_W = CFG['struct_pivot_w']


def ema_series(values, n):
    k = 2 / (n + 1)
    e = values[0]
    out = []
    for x in values:
        e = x * k + e * (1 - k)
        out.append(e)
    return out


def rsi_series(closes, n=14):
    rs = [None] * len(closes)
    g = l = 0.0
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        if i <= n:
            g += max(d, 0) / n
            l += max(-d, 0) / n
        else:
            g = (g * (n - 1) + max(d, 0)) / n
            l = (l * (n - 1) + max(-d, 0)) / n
        if i >= n:
            rs[i] = 100.0 if l == 0 else 100 - 100 / (1 + g / l)
    return rs


def atr_value(candles, n=14):
    tr = []
    for i in range(1, len(candles)):
        tr.append(max(
            candles[i]['h'] - candles[i]['l'],
            abs(candles[i]['h'] - candles[i - 1]['c']),
            abs(candles[i]['l'] - candles[i - 1]['c']),
        ))
    if len(tr) < n:
        return sum(tr) / len(tr) if tr else 0.0
    return sum(tr[-n:]) / n


def swing_points(candles, w=TREN_W):
    ph, pl = [], []
    for i in range(w, len(candles) - w):
        H = L = True
        for j in range(1, w + 1):
            if candles[i]['h'] < candles[i - j]['h'] or candles[i]['h'] <= candles[i + j]['h']:
                H = False
            if candles[i]['l'] > candles[i - j]['l'] or candles[i]['l'] >= candles[i + j]['l']:
                L = False
        if H:
            ph.append((i, candles[i]['h']))
        if L:
            pl.append((i, candles[i]['l']))
    return ph, pl


def adx_value(candles, n=14):
    if len(candles) < n + 2:
        return 0.0
    plus_dm, minus_dm, tr_list = [], [], []
    for i in range(1, len(candles)):
        up = candles[i]['h'] - candles[i - 1]['h']
        down = candles[i - 1]['l'] - candles[i]['l']
        plus_dm.append(up if up > down and up > 0 else 0.0)
        minus_dm.append(down if down > up and down > 0 else 0.0)
        tr_list.append(max(
            candles[i]['h'] - candles[i]['l'],
            abs(candles[i]['h'] - candles[i - 1]['c']),
            abs(candles[i]['l'] - candles[i - 1]['c']),
        ))

    def wilder(data, period):
        if len(data) < period:
            return []
        out = [sum(data[:period])]
        for i in range(period, len(data)):
            out.append(out[-1] - (out[-1] / period) + data[i])
        return out

    atr_s = wilder(tr_list, n)
    plus_s = wilder(plus_dm, n)
    minus_s = wilder(minus_dm, n)
    if not atr_s or not plus_s or not minus_s:
        return 0.0

    dx = []
    for a, p, m in zip(atr_s, plus_s, minus_s):
        if a <= 0:
            dx.append(0.0)
            continue
        plus_di = 100.0 * p / a
        minus_di = 100.0 * m / a
        denom = plus_di + minus_di
        dx.append(0.0 if denom == 0 else 100.0 * abs(plus_di - minus_di) / denom)

    if len(dx) < n:
        return sum(dx) / len(dx) if dx else 0.0
    adx_val = sum(dx[:n]) / n
    for i in range(n, len(dx)):
        adx_val = ((adx_val * (n - 1)) + dx[i]) / n
    return adx_val


def classify_trend(candles):
    empty = {'arah': 0, 'label': 'campur', 'adx': 0.0, 'struktur': 0, 'ema_bias': 0,
             'puncak': [], 'lembah': [], 'alasan': 'data kurang'}
    if len(candles) < 40:
        return empty

    cl = [x['c'] for x in candles]
    e_fast = ema_series(cl, CFG['ema_fast'])
    e_slow = ema_series(cl, CFG['ema_slow'])
    adx_v = adx_value(candles, CFG['adx_period'])
    adx_min = CFG['adx_trend_min']
    adx_side = CFG['adx_sideways_max']

    ph, pl = swing_points(candles, TREN_W)
    struktur = 0
    if len(ph) >= 2 and len(pl) >= 2:
        if ph[-1][1] > ph[-2][1] and pl[-1][1] > pl[-2][1]:
            struktur = 1
        elif ph[-1][1] < ph[-2][1] and pl[-1][1] < pl[-2][1]:
            struktur = -1
    ema_bias = 1 if e_fast[-1] > e_slow[-1] else (-1 if e_fast[-1] < e_slow[-1] else 0)

    arah, alasan = 0, []
    if struktur == 0:
        alasan.append('struktur campur')
    if struktur != 0 and ema_bias != struktur:
        alasan.append('EMA berlawanan')
    if adx_v < adx_min:
        alasan.append(f'ADX {adx_v:.1f} < {adx_min:g}')
    if struktur != 0 and ema_bias == struktur and adx_v >= adx_min:
        arah = struktur

    if arah > 0:
        label = 'bullish'
    elif arah < 0:
        label = 'bearish'
    elif adx_v < adx_side:
        label = 'sideways'
    else:
        label = 'campur'

    return {'arah': arah, 'label': label, 'adx': adx_v, 'struktur': struktur,
            'ema_bias': ema_bias, 'puncak': ph[-2:], 'lembah': pl[-2:],
            'alasan': ', '.join(alasan) or 'ok'}


def range_bounds(candles, arah, ph, pl):
    if arah > 0:
        i_hl, hl = pl[-1]
        hh = max(ph[-1][1], max(x['h'] for x in candles[i_hl:]))
        return hl, hh
    i_hh, hh = ph[-1]
    hl = min(pl[-1][1], min(x['l'] for x in candles[i_hh:]))
    return hl, hh


def range_bounds_sideways(candles, ph, pl):
    awal = max(0, len(candles) - CFG['sideways_lookback'])
    ph_w = [p for i, p in ph if i >= awal]
    pl_w = [p for i, p in pl if i >= awal]
    n_min = CFG['sideways_min_swings']
    if len(ph_w) < n_min or len(pl_w) < n_min:
        return None
    return min(pl_w), max(ph_w)


def build_grid(arah, harga, hl, hh, atr_v, batas_atas=None, batas_bawah=None):
    if arah == 0 or atr_v <= 0 or hh <= hl:
        return []
    jarak = CFG['grid_spacing_atr'] * atr_v
    if jarak <= 0:
        return []
    near = CFG['near_atr_mult'] * atr_v
    maks = CFG['grid_max_levels']

    level, k = [], 0
    if arah > 0:
        atas = min(hh, harga, batas_atas if batas_atas is not None else hh)
        while True:
            h = hl + (k + 0.5) * jarak
            if h >= atas:
                break
            if harga - h <= near:
                level.append(h)
            k += 1
            if k > 10_000:
                break
        level.sort(reverse=True)
        prefix = 'S'
    else:
        bawah = max(hl, harga, batas_bawah if batas_bawah is not None else hl)
        while True:
            h = hh - (k + 0.5) * jarak
            if h <= bawah:
                break
            if h - harga <= near:
                level.append(h)
            k += 1
            if k > 10_000:
                break
        level.sort()
        prefix = 'R'
    level = level[:maks]
    return [(f'{prefix}{i+1}', h) for i, h in enumerate(level)]


# ═══════════════════════════════════════════════════════════════
# ANALISIS
# ═══════════════════════════════════════════════════════════════
def analyze_token(candles, arah_hint=None):
    score_min = CFG['score_min']
    tren = classify_trend(candles)
    arah_det = tren['arah']
    label = tren['label']
    harga = candles[-1]['c'] if candles else 0.0
    atr_v = atr_value(candles, CFG['atr_period']) if candles else 0.0
    adx_v = tren['adx']
    ts = candles[-1]['t'] if candles else None

    ph = pl = []
    if len(candles) >= 40:
        ph, pl = swing_points(candles, TREN_W)

    mode, arah_trade = 'skip', 0
    hl = hh = mid = None
    grid = []
    range_min = CFG['range_min_atr']

    if arah_det != 0 and ph and pl:
        mode, arah_trade = 'tren', arah_det
        hl, hh = range_bounds(candles, arah_det, ph, pl)
        mid = (hl + hh) / 2
        grid = build_grid(arah_det, harga, hl, hh, atr_v)
    elif label == 'sideways' and CFG['sideways_enabled'] and ph and pl:
        batas = range_bounds_sideways(candles, ph, pl)
        range_min = CFG['sideways_range_min_atr']
        if batas is not None:
            hl, hh = batas
            mid = (hl + hh) / 2
            if hl < harga < hh:
                mode = 'netral'
                arah_trade = 1 if harga < mid else -1
                if arah_trade > 0:
                    grid = build_grid(1, harga, hl, hh, atr_v, batas_atas=mid)
                else:
                    grid = build_grid(-1, harga, hl, hh, atr_v, batas_bawah=mid)

    range_atr = ((hh - hl) / atr_v) if (hh is not None and atr_v > 0) else 0.0

    ekstrem = False
    if candles and atr_v > 0:
        body = abs(candles[-1]['c'] - candles[-1]['o'])
        ekstrem = body > CFG['extreme_body_atr'] * atr_v

    if mode == 'tren':
        cocok = arah_hint in (None, 0) or arah_hint == arah_det
        adx_ok = adx_v >= CFG['adx_trend_min']
    elif mode == 'netral':
        cocok = True
        adx_ok = adx_v < CFG['adx_sideways_max']
    else:
        cocok, adx_ok = False, False

    jarak_atr = None
    if grid and atr_v > 0:
        jarak_atr = min(abs(harga - h) for _, h in grid) / atr_v

    syarat = [
        mode in ('tren', 'netral') and cocok,
        adx_ok,
        range_atr >= range_min,
        False,
        bool(grid),
    ]

    near_max = max(CFG['near_atr_mult'], 0.1)
    s_tren = 30 if syarat[0] else 0
    s_adx = (15 + min(10.0, max(0.0, adx_v - CFG['adx_trend_min']))) if (syarat[1] and mode == 'tren') else (15 if syarat[1] else 0)
    s_dekat = 20 * max(0.0, 1 - jarak_atr / near_max) if (grid and jarak_atr is not None) else 0
    s_range = 15 if syarat[2] else 0
    s_tenang = 0 if ekstrem else 10
    mentah = int(round(s_tren + s_adx + s_dekat + s_range + s_tenang))
    syarat[3] = mentah >= score_min
    layak = all(syarat) and not ekstrem

    if not grid:
        zona = 'tanpa_grid'
    elif jarak_atr is not None and jarak_atr <= 1.0:
        zona = 'dekat_grid'
    else:
        zona = 'dalam_jangkauan'

    cl = [x['c'] for x in candles]
    rsi_all = rsi_series(cl) if len(cl) > 15 else []
    rsi_v = rsi_all[-1] if rsi_all else None

    return {
        'arah': arah_det, 'mode': mode, 'arah_trade': arah_trade, 'label': label,
        'harga': harga, 'atr': atr_v, 'adx': adx_v, 'HL': hl, 'HH': hh, 'mid': mid,
        'range_atr': range_atr, 'grid': grid, 'syarat': syarat, 'layak': layak,
        'ekstrem': ekstrem, 'mentah': mentah, 'skor': mentah, 'zona': zona,
        'rsi': rsi_v, 'candle_timestamp': ts, 'jarak_atr': jarak_atr,
        'jarak_sr': (min(abs(harga - h) for _, h in grid) / harga * 100) if (grid and harga) else 0.0,
        'tren_info': {'tren': tren['struktur'],
                      'puncak': [p for _, p in tren['puncak']],
                      'lembah': [p for _, p in tren['lembah']]},
        'alasan_tren': tren['alasan'],
    }


# ═══════════════════════════════════════════════════════════════
# SCREENER 
# ═══════════════════════════════════════════════════════════════
STABLECOIN = {'USDC', 'USDE', 'FDUSD', 'TUSD', 'DAI', 'USDD', 'USDT'}
URL_KONTRAK = "https://api.bitget.com/api/v2/mix/market/contracts?productType=usdt-futures"


def get_rwa_bases():
    if not CFG['exclude_rwa']:
        return set()
    try:
        with urllib.request.urlopen(URL_KONTRAK, timeout=20) as resp:
            payload = json.load(resp)
        rows = payload.get('data') if isinstance(payload, dict) else None
        result = set()
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict) and str(row.get('isRwa', '')).upper() == 'YES':
                    base = str(row.get('baseCoin') or '').strip().upper()
                    if base:
                        result.add(base)
        return result
    except Exception as e:
        print(f"  ⚠ RWA list gagal: {type(e).__name__}: {e}")
        return set()


def screen_universe(client):
    print(f"\n[SCAN] granularity={CFG['granularity']}, bars={CFG['candle_limit']}")
    insts = client.get_instruments()
    inst_map = {i['symbol']: i for i in insts if i.get('symbol')}
    tickers = client.get_tickers_all()
    ticker_map = {t['symbol']: t for t in tickers if t.get('symbol')}

    blacklist = {s.strip().upper() for s in CFG['screener_blacklist'] if s.strip()}
    watchlist = {s.strip().upper() for s in CFG['watchlist'] if s.strip()}
    rwa = get_rwa_bases()

    candidates = []
    stats = {'total': 0, 'stbl': 0, 'bl': 0, 'rwa': 0, 'vol': 0, 'data': 0}

    for symbol, inst in inst_map.items():
        stats['total'] += 1
        if not symbol.endswith('USDT'):
            continue
        base = symbol.replace('USDT', '').upper()
        if base in STABLECOIN:
            stats['stbl'] += 1
            continue
        if base in blacklist:
            stats['bl'] += 1
            continue
        if base in rwa and base not in watchlist:
            stats['rwa'] += 1
            continue

        t = ticker_map.get(symbol)
        if not t:
            stats['data'] += 1
            continue
        try:
            vol24 = float(t.get('usdtVolume') or t.get('quoteVolume') or 0)
            bid = float(t.get('bidPr') or t.get('bidPrice') or 0)
            ask = float(t.get('askPr') or t.get('askPrice') or 0)
            last = float(t.get('lastPr') or t.get('lastPrice') or 0)
        except (TypeError, ValueError):
            stats['data'] += 1
            continue

        if vol24 < CFG['penyaring_vol_min_usdt']:
            stats['vol'] += 1
            continue
        if bid <= 0 or ask <= 0 or last <= 0:
            stats['data'] += 1
            continue

        spread_bps = (ask - bid) / last * 10_000
        if spread_bps > CFG['max_spread_bps']:
            continue

        slot = CFG['capital_usdt'] * CFG['qty_per_grid_pct']
        try:
            min_notional = float(inst.get('minTradeUSDT') or 5)
        except (TypeError, ValueError):
            min_notional = 5
        if min_notional > slot * 0.9:
            continue

        candidates.append({
            'symbol': symbol, 'base': base, 'last': last,
            'vol24': vol24, 'spread_bps': spread_bps,
        })

    print(f"  Universe: {stats['total']} | stablecoin: {stats['stbl']} | blacklist: {stats['bl']} "
          f"| RWA: {stats['rwa']} | vol rendah: {stats['vol']} | data kosong: {stats['data']}")
    print(f"  Kandidat setelah filter awal: {len(candidates)}")

    candidates.sort(key=lambda x: x['vol24'], reverse=True)
    candidates = candidates[:CFG['penyaring_top_volume']]

    deep_ok = []
    for c in candidates:
        try:
            raw = client.get_candles(c['symbol'], limit=CFG['candle_limit'])
        except Exception:
            continue
        if not raw or len(raw) < max(100, CFG['candle_limit'] // 2):
            continue

        candles = [{'t': r[0], 'o': float(r[1]), 'h': float(r[2]),
                    'l': float(r[3]), 'c': float(r[4])} for r in raw]

        try:
            analysis = analyze_token(candles)
        except Exception as e:
            print(f"  ⚠ {c['symbol']}: analyze gagal ({e})")
            continue

        if not analysis['layak']:
            continue

        atr_pct = (analysis['atr'] / analysis['harga']) if analysis['harga'] > 0 else 0
        if atr_pct < CFG['min_atr_pct']:
            continue
        if atr_pct > CFG['max_atr_pct']:
            continue

        # Score akhir = indikator skor + liquidity bonus
        liq_bonus = min(math.log10(max(c['vol24'], 1e6) / 1e6) * 5, 15)
        analysis['final_score'] = analysis['skor'] + liq_bonus
        analysis['symbol'] = c['symbol']
        analysis['vol24'] = c['vol24']
        analysis['spread_bps'] = c['spread_bps']
        analysis['atr_pct'] = atr_pct
        deep_ok.append(analysis)

    deep_ok.sort(key=lambda x: x['final_score'], reverse=True)

    print(f"  Eligible setelah deep-scan: {len(deep_ok)}")
    for a in deep_ok[:10]:
        print(f"    ✅ {a['symbol']:15s} score={a['final_score']:6.1f} "
              f"mode={a['mode']:6s} label={a['label']:8s} "
              f"atr={a['atr_pct']*100:5.2f}% adx={a['adx']:5.1f}")

    picked = [a['symbol'] for a in deep_ok[:CFG['screener_max_symbols']]]
    print(f"  PICKED: {picked}")
    return picked, {a['symbol']: a for a in deep_ok}


# ═══════════════════════════════════════════════════════════════
# STATE & PERSISTENCE
# ═══════════════════════════════════════════════════════════════
def load_state():
    if STATE_FILE.exists():
        try:
            st = json.loads(STATE_FILE.read_text(encoding='utf-8'))
            if isinstance(st, dict):
                return st
        except Exception:
            pass
    return {}


def save_state(state):
    to_save = {k: v for k, v in state.items() if not str(k).startswith('_')}
    STATE_FILE.write_text(json.dumps(to_save, indent=2, default=str), encoding='utf-8')


# ═══════════════════════════════════════════════════════════════
# POSITION INFO DISPLAY
# ═══════════════════════════════════════════════════════════════
def display_positions(client):
    try:
        positions = client.get_positions()
    except Exception as e:
        print(f"  ⚠ get_positions: {e}")
        return []

    open_pos = []
    for p in positions:
        try:
            qty = abs(float(p.get('total', 0) or p.get('available', 0) or 0))
            if qty <= 0:
                continue
            sym = p.get('symbol', '?')
            side = (p.get('holdSide') or p.get('posSide') or '?').lower()
            entry = float(p.get('averageOpenPrice') or p.get('openPriceAvg') or p.get('openAvgPrice') or 0)
            liq = float(p.get('liquidationPrice') or p.get('liqPrice') or 0)
            mark = float(p.get('markPrice') or 0)
            upnl = float(p.get('unrealizedPL') or p.get('unrealizedPnl') or 0)
            open_pos.append({
                'symbol': sym, 'side': side, 'qty': qty,
                'entry': entry, 'liq': liq, 'mark': mark, 'upnl': upnl,
            })
        except (TypeError, ValueError):
            continue

    if not open_pos:
        print("  Positions: (none)")
        return []

    print(f"  Positions ({len(open_pos)} open):")
    for p in open_pos:
        pnl_sign = '+' if p['upnl'] >= 0 else ''
        print(f"    {p['symbol']:12s} {p['side']:5s} | qty {p['qty']:.6f} | "
              f"entry ${p['entry']:.4f} | liq ${p['liq']:.4f} | "
              f"PnL {pnl_sign}${p['upnl']:.2f}")
    return open_pos


# ═══════════════════════════════════════════════════════════════
# EMERGENCY HALT
# ═══════════════════════════════════════════════════════════════
def check_emergency_bar(candles):
    """Cek single bar crash/spike > 20% atau adaptive 10×ATR."""
    if len(candles) < 2:
        return None
    prev_c = candles[-2]['c']
    curr_c = candles[-1]['c']
    if prev_c <= 0:
        return None
    bar_return = (curr_c - prev_c) / prev_c

    fixed_thresh = CFG['emergency_single_bar_pct']
    threshold = fixed_thresh
    adaptive = None
    if CFG['emergency_use_adaptive']:
        recent = candles[-50:] if len(candles) >= 50 else candles
        atr_avg = atr_value(recent, CFG['atr_period'])
        if atr_avg > 0:
            adaptive = CFG['emergency_atr_mult'] * (atr_avg / prev_c)
            threshold = min(fixed_thresh, adaptive)

    if abs(bar_return) > threshold:
        return {
            'bar_return': bar_return,
            'threshold_used': threshold,
            'fixed_thresh': fixed_thresh,
            'adaptive_thresh': adaptive,
        }
    return None


def check_emergency_liq(positions):
    """Return list posisi yang jaraknya ke likuidasi < threshold."""
    risky = []
    for p in positions:
        if p['liq'] <= 0 or p['mark'] <= 0:
            continue
        if p['side'] == 'long':
            dist = (p['mark'] - p['liq']) / p['mark']
        else:
            dist = (p['liq'] - p['mark']) / p['mark']
        if dist < CFG['emergency_near_liq_dist']:
            risky.append({**p, 'liq_dist': dist})
    return risky


def check_emergency_trend_flip(client, state):
    """Cek apakah trend flip berlawanan dengan posisi aktif."""
    actions = []
    try:
        positions = client.get_positions()
    except Exception:
        return actions

    for p in positions:
        try:
            qty = abs(float(p.get('total', 0) or 0))
            if qty <= 0:
                continue
            sym = p.get('symbol')
            side = (p.get('holdSide') or p.get('posSide') or '').lower()
            if not sym or side not in ('long', 'short'):
                continue

            raw = client.get_candles(sym, limit=CFG['candle_limit'])
            if not raw or len(raw) < 100:
                continue
            candles = [{'t': r[0], 'o': float(r[1]), 'h': float(r[2]),
                        'l': float(r[3]), 'c': float(r[4])} for r in raw]
            analysis = analyze_token(candles)
            arah_new = analysis['arah']

            if side == 'long' and arah_new == -1:
                actions.append({'symbol': sym, 'side': side, 'reason': 'trend_flip_bearish',
                                'detail': f'arah 1→-1, entry ${p.get("averageOpenPrice", "?")}'})
            elif side == 'short' and arah_new == 1:
                actions.append({'symbol': sym, 'side': side, 'reason': 'trend_flip_bullish',
                                'detail': f'arah -1→1, entry ${p.get("averageOpenPrice", "?")}'})
        except Exception:
            continue
    return actions


# ═══════════════════════════════════════════════════════════════
# ORDER EXECUTION
# ═══════════════════════════════════════════════════════════════
def get_precision(inst):
    if not inst:
        return 3, 2
    qty_prec, price_prec = 3, 2
    try:
        sm = str(inst.get('sizeMultiplier', '0.001'))
        qty_prec = len(sm.split('.')[1]) if '.' in sm else 3
    except Exception:
        pass
    try:
        pp = inst.get('pricePlace')
        if pp is not None:
            price_prec = int(pp)
    except Exception:
        pass
    return qty_prec, price_prec


def rnd(v, prec):
    return float(f'{v:.{prec}f}')


def exec_order(client, symbol, side, pos_side, order_type, qty, price=None,
               reduce_only=False, dry_run=True, inst=None):
    qty_prec, price_prec = get_precision(inst)
    qty_r = rnd(qty, qty_prec)
    if qty_r <= 0:
        return None

    price_r = rnd(price, price_prec) if price else None
    price_str = f'@{price_r}' if price_r else ''
    print(f"    → {order_type.upper()} {side.upper()} {symbol} qty={qty_r} {price_str}"
          f"{' reduceOnly' if reduce_only else ''}")

    if dry_run:
        return {'dry_run': True}

    try:
        return client.place_order(symbol, side, pos_side, order_type, qty_r,
                                  price=price_r, reduce_only=reduce_only)
    except Exception as e:
        print(f"    ❌ ORDER REJECT: {e}")
        log_journal({'event': 'order_reject', 'symbol': symbol,
                     'side': side, 'qty': qty_r, 'error': str(e)})
        telegram_alert(f"ORDER REJECT {symbol} {side}: {e}", 'WARN')
        return None


def close_symbol_all(client, symbol, dry_run=True):
    """Close semua posisi + cancel semua order untuk simbol."""
    print(f"  🔴 CLOSE ALL {symbol}")
    client.cancel_all(symbol) if not dry_run else None
    for side in ('long', 'short'):
        try:
            if not dry_run:
                client.close_position(symbol, side)
            else:
                print(f"    [DRY] close {side}")
        except Exception as e:
            print(f"    ⚠ close {side}: {e}")


# ═══════════════════════════════════════════════════════════════
# GRID EXECUTION
# ═══════════════════════════════════════════════════════════════
def place_grid_orders(client, symbol, analysis, cfg, inst, dry_run=True):
    """
    Place grid orders berdasarkan mode:
    - tren + arah 1  : grid buy di bawah (long grid)
    - tren + arah -1 : grid sell di atas (short grid)
    - netral         : dua grid (buy bawah + sell atas)
    """
    mode = analysis['mode']
    arah = analysis['arah_trade']
    grid = analysis['grid']
    harga = analysis['harga']
    slot_value = cfg['capital_usdt'] * cfg['qty_per_grid_pct']
    lev = cfg['leverage']

    if not grid:
        print("    ⚠ grid kosong")
        return

    if mode == 'tren':
        if arah > 0:
            print(f"    📊 GRID LONG {len(grid)} level")
            for name, price in grid:
                qty = (slot_value * lev) / price
                exec_order(client, symbol, 'buy', 'long', 'limit', qty, price,
                           dry_run=dry_run, inst=inst)
        else:
            print(f"    📊 GRID SHORT {len(grid)} level")
            for name, price in grid:
                qty = (slot_value * lev) / price
                exec_order(client, symbol, 'sell', 'short', 'limit', qty, price,
                           dry_run=dry_run, inst=inst)

    elif mode == 'netral':
        # Build DUA grid: buy bawah + sell atas
        hl, hh, mid, atr_v = analysis['HL'], analysis['HH'], analysis['mid'], analysis['atr']
        buy_grid = build_grid(1, harga, hl, hh, atr_v, batas_atas=hh)
        sell_grid = build_grid(-1, harga, hl, hh, atr_v, batas_bawah=hl)

        print(f"    📊 GRID NETRAL: {len(buy_grid)} buy + {len(sell_grid)} sell")
        for name, price in buy_grid:
            qty = (slot_value * lev) / price
            exec_order(client, symbol, 'buy', 'long', 'limit', qty, price,
                       dry_run=dry_run, inst=inst)
        for name, price in sell_grid:
            qty = (slot_value * lev) / price
            exec_order(client, symbol, 'sell', 'short', 'limit', qty, price,
                       dry_run=dry_run, inst=inst)
          
def get_order_history(client, symbol, limit=50):
    """
    Fetch order history untuk mendeteksi filled vs cancel.
    Bitget UTA v3: GET /api/v3/trade/history-orders
    """
    try:
        return client._request('GET', '/api/v3/trade/history-orders', {
            'category': 'USDT-FUTURES',
            'symbol': symbol,
            'limit': str(limit),
        }) or []
    except Exception as e:
        print(f"    ⚠ history_orders: {e}")
        return []

# ------ Sync Grid Fills --------

def sync_grid_fills(client, symbol, state, cfg, inst, dry_run=True):
    """
    Sinkronisasi state grid dengan kondisi aktual exchange.
    
    Return: (state_baru, cycles_completed)
    """
    grid = state.get('grid')
    if not grid:
        return state, 0
    
    # Fetch kondisi aktual
    try:
        open_orders = client.get_open_orders(symbol)
        positions = client.get_positions(symbol)
    except Exception as e:
        print(f"    ⚠ sync fetch gagal: {e}")
        return state, 0
    
    open_ids = {o.get('orderId') for o in open_orders if o.get('orderId')}
    
    # Fetch history (untuk deteksi filled vs cancel)
    history = client.get_history_orders(symbol, limit=50)
    history_map = {h.get('orderId'): h for h in history if h.get('orderId')}
    
    # Hitung posisi aktual
    pos_qty = 0.0
    pos_side = None
    for p in positions:
        q = abs(float(p.get('total', 0) or 0))
        if q > 0:
            pos_qty = q
            pos_side = (p.get('holdSide') or p.get('posSide') or '').lower()
            break
    
    cycles_completed = 0
    buy_levels = grid.get('buy_levels', [])
    tp_levels = grid.get('tp_levels', [])
    
    # ═══ CEK BUY LEVELS ═══
    for lvl in buy_levels:
        oid = lvl.get('order_id')
        if not oid or lvl.get('filled'):
            continue
        
        if oid in open_ids:
            # Masih pending, skip
            continue
        
        # Order hilang dari open_orders. Filled atau cancel?
        hist = history_map.get(oid)
        if hist:
            status = (hist.get('status') or '').lower()
            filled_qty = float(hist.get('accFillSz') or hist.get('filledQty') or 0)
            
            if status in ('filled', 'partial_filled') and filled_qty > 0:
                # Benar-benar filled
                print(f"    🟢 BUY filled: {lvl['price']:.4f} qty={filled_qty:.6f}")
                lvl['filled'] = True
                lvl['filled_qty'] = filled_qty
                lvl['filled_at'] = datetime.now().isoformat()
                
                # Place TP sell di atasnya
                tp_price = lvl['price'] * (1 + cfg['grid_spacing_atr'] * analysis_atr_pct(grid))
                # Alternatif: TP = next sell level, atau grid_spacing_atr × ATR
                # Untuk simplisitas, pakai spacing dari grid config
                
                # Hitung TP berdasarkan level grid yang lebih tinggi
                # (level buy berikutnya ke atas + spacing)
                tp_price = calculate_tp_price(lvl['price'], grid, cfg)
                
                tp_result = place_tp_order(client, symbol, lvl, tp_price,
                                          filled_qty, inst, dry_run)
                
                if tp_result is not None:
                    tp_levels.append({
                        'entry_price': lvl['price'],
                        'entry_order_id': oid,
                        'tp_price': tp_price,
                        'qty': filled_qty,
                        'order_id': tp_result.get('orderId') if isinstance(tp_result, dict) else None,
                        'created_at': datetime.now().isoformat(),
                    })
                    log_journal({
                        'event': 'grid_buy_filled',
                        'symbol': symbol,
                        'price': lvl['price'],
                        'tp': tp_price,
                        'qty': filled_qty,
                    })
            elif status in ('canceled', 'cancelled'):
                # Cancel — reset level tanpa TP
                print(f"    ⚪ BUY canceled: {lvl['price']:.4f}")
                lvl['order_id'] = None
                lvl['filled'] = False
        else:
            # Tidak ada di history juga. Kemungkinan:
            # - Order expired
            # - Bug di API
            # Reset saja, biar di-replace cycle berikutnya
            print(f"    ⚠ Order {oid} hilang tanpa history, reset")
            lvl['order_id'] = None
    
    # ═══ CEK TP LEVELS ═══
    remaining_tp = []
    for tp in tp_levels:
        oid = tp.get('order_id')
        if not oid:
            # TP belum terpasang (bug), coba place lagi
            print(f"    ⚠ TP tanpa order_id, retry placement")
            hist_buy = history_map.get(tp.get('entry_order_id'))
            if hist_buy and float(hist_buy.get('accFillSz') or 0) > 0:
                # Buy terisi, coba place TP
                result = place_tp_order(client, symbol, 
                                       {'price': tp['entry_price']},
                                       tp['tp_price'], tp['qty'], inst, dry_run)
                if result:
                    tp['order_id'] = result.get('orderId')
                    remaining_tp.append(tp)
            continue
        
        if oid in open_ids:
            # Masih pending
            remaining_tp.append(tp)
            continue
        
        # TP order hilang. Filled?
        hist = history_map.get(oid)
        if hist:
            status = (hist.get('status') or '').lower()
            filled_qty = float(hist.get('accFillSz') or hist.get('filledQty') or 0)
            
            if status in ('filled', 'partial_filled') and filled_qty > 0:
                # TP filled — cycle complete!
                pnl = (tp['tp_price'] - tp['entry_price']) * filled_qty
                fee_est = filled_qty * tp['tp_price'] * (cfg['taker_bps'] / 10_000)
                net_pnl = pnl - fee_est
                
                print(f"    🔵 TP filled: entry={tp['entry_price']:.4f} "
                      f"exit={tp['tp_price']:.4f} PnL=${net_pnl:+.2f}")
                
                cycles_completed += 1
                
                log_journal({
                    'event': 'grid_cycle_complete',
                    'symbol': symbol,
                    'entry': tp['entry_price'],
                    'exit': tp['tp_price'],
                    'qty': filled_qty,
                    'pnl_gross': pnl,
                    'fee_est': fee_est,
                    'pnl_net': net_pnl,
                })
                telegram_alert(
                    f"✅ Grid cycle {symbol}: +${net_pnl:.2f} "
                    f"({tp['entry_price']:.2f}→{tp['tp_price']:.2f})",
                    'OK'
                )
                
                # Reset buy level untuk reuse
                for lvl in buy_levels:
                    if abs(lvl['price'] - tp['entry_price']) < 1e-6:
                        lvl['filled'] = False
                        lvl['order_id'] = None
                        lvl['filled_qty'] = 0
                        break
            elif status in ('canceled', 'cancelled'):
                # TP cancel (mungkin range break)
                print(f"    ⚪ TP canceled: {tp['tp_price']:.4f}")
                # Tidak append ke remaining — TP hilang
                # Buy level di-reset untuk re-entry
                for lvl in buy_levels:
                    if abs(lvl['price'] - tp['entry_price']) < 1e-6:
                        lvl['filled'] = False
                        lvl['order_id'] = None
                        break
        else:
            print(f"    ⚠ TP {oid} hilang tanpa history")
    
    # ═══ INVENTORY CAP CHECK ═══
    current_inventory_value = sum(
        lvl['price'] * lvl.get('filled_qty', 0)
        for lvl in buy_levels if lvl.get('filled')
    )
    max_inventory = cfg['capital_usdt'] * cfg['leverage'] * cfg['max_inventory_pct']
    
    if current_inventory_value >= max_inventory * 0.95:
        # Cancel pending buy yang belum filled
        for lvl in buy_levels:
            oid = lvl.get('order_id')
            if oid and not lvl.get('filled'):
                print(f"    🛡 Inventory cap — cancel pending BUY @ {lvl['price']:.4f}")
                if not dry_run:
                    try:
                        client._request('POST', '/api/v3/trade/cancel-order', body={
                            'category': 'USDT-FUTURES',
                            'symbol': symbol,
                            'orderId': oid,
                        })
                    except Exception as e:
                        print(f"    ⚠ cancel gagal: {e}")
                lvl['order_id'] = None
    
    # ═══ SIMPAN STATE ═══
    grid['buy_levels'] = buy_levels
    grid['tp_levels'] = remaining_tp
    state['grid'] = grid
    
    if cycles_completed > 0:
        state['total_cycles'] = state.get('total_cycles', 0) + cycles_completed
    
    return state, cycles_completed

# -------- Helper Functions ----------- 
def analysis_atr_pct(grid):
    """Estimasi ATR% dari grid levels (fallback)."""
    if not grid.get('buy_levels'):
        return 0.01
    prices = [lvl['price'] for lvl in grid['buy_levels']]
    if len(prices) < 2:
        return 0.01
    spacing = abs(prices[0] - prices[1]) / prices[0]
    return spacing


def calculate_tp_price(entry_price, grid, cfg):
    """
    Hitung TP price berdasarkan spacing grid.
    Prioritas: cari level sell terdekat di atas entry,
    kalau tidak ada, pakai spacing dari GRID_SPACING_ATR × ATR.
    """
    # Coba cari level sell di grid
    sell_levels = grid.get('sell_levels', [])
    candidates = [s['price'] for s in sell_levels 
                  if s['price'] > entry_price * 1.005]  # minimal 0.5% di atas
    
    if candidates:
        return min(candidates)
    
    # Fallback: spacing dari config
    atr_pct = analysis_atr_pct(grid)
    spacing = cfg['grid_spacing_atr'] * atr_pct
    return entry_price * (1 + spacing)


def place_tp_order(client, symbol, buy_level, tp_price, qty, inst, dry_run=True):
    """Place TP sell untuk buy level yang sudah filled."""
    try:
        result = exec_order(
            client, symbol, 'sell', 'long', 'limit',
            qty, tp_price, reduce_only=True, dry_run=dry_run, inst=inst
        )
        return result
    except Exception as e:
        print(f"    ❌ TP placement gagal: {e}")
        log_journal({
            'event': 'tp_placement_failed',
            'symbol': symbol,
            'entry': buy_level.get('price'),
            'tp': tp_price,
            'qty': qty,
            'error': str(e),
        })
        return None

# ═══════════════════════════════════════════════════════════════
# MAIN STEP
# ═══════════════════════════════════════════════════════════════
def run_step(client, state, cfg, dry_run):
    print(f"\n{'═' * 65}")
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] STEP  (mode={'DRY' if dry_run else cfg['mode'].upper()})")

    # Pause?
    if state.get('paused'):
        print("  ⏸  PAUSED")
        return state

    if state.get('halted'):
        print("  ⏸  HALTED — jalankan --resume untuk clear")
        display_positions(client)
        return state

    # 1. Emergency check PALING DULU
    print("\n  [EMERGENCY CHECK]")
    positions_raw = client.get_positions()

    # 1a. Trend flip
    flips = check_emergency_trend_flip(client, state)
    if flips:
        for f in flips:
            print(f"    🚨 TREND FLIP: {f['symbol']} {f['side']} — {f['reason']}")
            close_symbol_all(client, f['symbol'], dry_run)
            log_journal({'event': 'emergency_trend_flip', **f})
            telegram_alert(f"🚨 TREND FLIP {f['symbol']} {f['side']}", 'CRIT')
        if cfg['emergency_halt_after']:
            state['halted'] = True
            state['halted_reason'] = 'trend_flip'
            save_state(state)
            print("  ⏸  HALT karena trend flip. Review lalu --resume.")
            return state

    # 1b. Single bar crash — cek untuk semua simbol dengan posisi
    for p in positions_raw:
        try:
            qty = abs(float(p.get('total', 0) or 0))
            if qty <= 0:
                continue
            sym = p.get('symbol')
            raw = client.get_candles(sym, limit=100)
            if not raw or len(raw) < 2:
                continue
            candles = [{'t': r[0], 'o': float(r[1]), 'h': float(r[2]),
                        'l': float(r[3]), 'c': float(r[4])} for r in raw]
            crash = check_emergency_bar(candles)
            if crash:
                print(f"    🚨 SINGLE BAR CRASH {sym}: {crash['bar_return']:.2%} "
                      f"(threshold {crash['threshold_used']:.2%})")
                close_symbol_all(client, sym, dry_run)
                log_journal({'event': 'emergency_bar_crash', 'symbol': sym, **crash})
                telegram_alert(f"🚨 BAR CRASH {sym}: {crash['bar_return']:.2%}", 'CRIT')
                if cfg['emergency_halt_after']:
                    state['halted'] = True
                    state['halted_reason'] = 'single_bar_crash'
                    save_state(state)
                    print("  ⏸  HALT karena bar crash. Review lalu --resume.")
                    return state
        except Exception:
            continue

    # 1c. Near liquidation
    current_positions = display_positions(client)
    risky = check_emergency_liq(current_positions)
    if risky:
        for r in risky:
            print(f"    🚨 NEAR LIQUIDATION {r['symbol']} {r['side']} "
                  f"(dist {r['liq_dist']:.2%})")
            close_symbol_all(client, r['symbol'], dry_run)
            log_journal({'event': 'emergency_near_liq', **{k: r[k] for k in ('symbol', 'side', 'liq_dist')}})
            telegram_alert(f"🚨 NEAR LIQ {r['symbol']} {r['liq_dist']:.2%}", 'CRIT')

    # 2. Balance & DD
    try:
        bal = client.get_balance()
    except Exception:
        bal = {}
    total_eq = bal.get('USDT', cfg['capital_usdt'])
    peak = max(state.get('peak_equity', total_eq), total_eq)
    state['peak_equity'] = peak
    dd = (total_eq - peak) / peak if peak > 0 else 0
    print(f"\n  Equity: {total_eq:.2f} | Peak: {peak:.2f} | DD: {dd:.2%}")

    if dd < -cfg['max_total_dd']:
        print(f"  🚨 KILL SWITCH DD {dd:.2%}")
        for sym in state.get('symbols', []):
            close_symbol_all(client, sym, dry_run)
        state['symbols'] = []
        state['halted'] = True
        state['halted_reason'] = 'max_dd'
        log_journal({'event': 'killswitch_dd', 'dd': dd})
        telegram_alert(f"🚨 KILL SWITCH DD {dd:.2%}", 'CRIT')
        save_state(state)
        return state

    # 3. Rescan universe?
    bar_count = state.get('bar_count', 0)
    need_scan = not state.get('symbols') or bar_count >= cfg['rescan_after_bars']

    if need_scan:
        print("\n  🔍 RESCAN universe...")
        picked, analyses = screen_universe(client)
        state['symbols'] = picked
        state['analyses'] = {s: {k: v for k, v in a.items()
                                 if k in ('mode', 'arah_trade', 'label', 'harga', 'grid', 'HL', 'HH', 'mid', 'atr', 'skor')}
                             for s, a in analyses.items()}
        state['bar_count'] = 0
        log_journal({'event': 'rescan', 'picked': picked})
        if not picked:
            print("  ⚠ Tidak ada simbol eligible")
            save_state(state)
            return state

    symbols = state.get('symbols', [])
    print(f"\n  Trading {len(symbols)} symbols: {symbols}")

    # 4. Trade per simbol
    for symbol in symbols:
       try:
           inst = next((i for i in client.get_instruments() if i.get('symbol') == symbol), None)
           if not inst:
               continue
        
       # ═══ BARU: Sync grid fills dari exchange SEBELUM analisis baru ═══
       sym_state = state.get('sym_state', {}).get(symbol, {})
        if sym_state.get('grid'):
            print(f"\n  ── {symbol} ── (sync fills)")
            sym_state, cycles = sync_grid_fills(
                client, symbol, sym_state, cfg, inst, dry_run
            )
            state.setdefault('sym_state', {})[symbol] = sym_state
            
            if cycles > 0:
                print(f"    ✅ {cycles} cycle completed")
        
        # ═══ Lanjut analisis & place grid baru ═══
        raw = client.get_candles(symbol, limit=cfg['candle_limit'])
        if not raw or len(raw) < max(100, cfg['candle_limit'] // 2):
            continue
        
        candles = [{'t': r[0], 'o': float(r[1]), 'h': float(r[2]),
                    'l': float(r[3]), 'c': float(r[4])} for r in raw]
        analysis = analyze_token(candles)
        
        print(f"\n  ── {symbol} ──")
        print(f"    mode={analysis['mode']} label={analysis['label']} "
              f"adx={analysis['adx']:.1f} skor={analysis['skor']}")
        
        if not analysis['layak']:
            print(f"    ⏭  Tidak layak")
            continue
        
        # Kalau grid sudah ada dan mode sama, jangan replace
        existing_grid = sym_state.get('grid')
        existing_mode = sym_state.get('grid_mode')
        
        if existing_grid and existing_mode == analysis['mode']:
            print(f"    ⏭  Grid {existing_mode} sudah aktif, skip replacement")
            continue
        
        # Kalau mode berubah, cancel grid lama dulu
        if existing_grid and existing_mode != analysis['mode']:
            print(f"    🔄 Mode berubah {existing_mode}→{analysis['mode']}, cancel grid lama")
            close_symbol_all(client, symbol, dry_run)
            sym_state['grid'] = None
        
        # Set leverage (info only)
        try:
            client.set_margin_mode(symbol, cfg['margin_mode'])
            client.set_leverage(symbol, cfg['leverage'])
        except Exception:
            pass
        
        # Place grid baru
        place_grid_orders(client, symbol, analysis, cfg, inst, dry_run)
        
        # Simpan grid state untuk sync berikutnya
        sym_state['grid'] = {
            'buy_levels': [
                {'price': price, 'order_id': None, 'filled': False, 'filled_qty': 0}
                for name, price in analysis['grid']
                if name.startswith('S')  # buy levels
            ],
            'sell_levels': [
                {'price': price}
                for name, price in analysis['grid']
                if name.startswith('R')  # sell levels (untuk netral)
            ],
            'tp_levels': [],
            'mode': analysis['mode'],
            'created_at': datetime.now().isoformat(),
        }
        sym_state['grid_mode'] = analysis['mode']
        state.setdefault('sym_state', {})[symbol] = sym_state
        
        log_journal({
            'event': 'grid_placed', 'symbol': symbol,
            'mode': analysis['mode'],
            'levels': len(analysis['grid']),
            'skor': analysis['skor'],
        })
    
    except Exception as e:
        print(f"  ❌ {symbol}: {e}")
        log_journal({'event': 'symbol_error', 'symbol': symbol, 'error': str(e)})
      
    for symbol in symbols:
        try:
            inst = next((i for i in client.get_instruments() if i.get('symbol') == symbol), None)
            if not inst:
                continue

            raw = client.get_candles(symbol, limit=cfg['candle_limit'])
            if not raw or len(raw) < max(100, cfg['candle_limit'] // 2):
                continue

            candles = [{'t': r[0], 'o': float(r[1]), 'h': float(r[2]),
                        'l': float(r[3]), 'c': float(r[4])} for r in raw]
            analysis = analyze_token(candles)

            print(f"\n  ── {symbol} ──")
            print(f"    mode={analysis['mode']} label={analysis['label']} "
                  f"adx={analysis['adx']:.1f} skor={analysis['skor']}")
            if analysis['HL'] and analysis['HH']:
                print(f"    range ${analysis['HL']:.2f} .. ${analysis['HH']:.2f} "
                      f"(mid ${analysis['mid']:.2f}, {analysis['range_atr']:.2f}×ATR)")
            print(f"    grid: {len(analysis['grid'])} level")

            if not analysis['layak']:
                print(f"    ⏭  Tidak layak ({analysis['alasan_tren']})")
                continue

            # Set leverage (info only, no guard)
            try:
                client.set_margin_mode(symbol, cfg['margin_mode'])
                client.set_leverage(symbol, cfg['leverage'])
            except Exception:
                pass

            # Place grid
            place_grid_orders(client, symbol, analysis, cfg, inst, dry_run)

            log_journal({
                'event': 'trade_cycle', 'symbol': symbol,
                'mode': analysis['mode'], 'arah_trade': analysis['arah_trade'],
                'grid_levels': len(analysis['grid']), 'skor': analysis['skor'],
            })

        except Exception as e:
            print(f"  ❌ {symbol}: {e}")
            log_journal({'event': 'symbol_error', 'symbol': symbol, 'error': str(e)})

    state['bar_count'] = bar_count + 1
    state['last_run'] = datetime.now().isoformat()
    save_state(state)
    return state


# ═══════════════════════════════════════════════════════════════
# TEST CONNECTION
# ═══════════════════════════════════════════════════════════════
def test_connection(client, cfg):
    print("\n[TEST-CONNECTION]")
    print(f"  Mode: {cfg['mode']} | Demo header: {client.demo}")
    print(f"  Granularity: {cfg['granularity']} | Candle limit: {cfg['candle_limit']}")
    print(f"  Leverage: {cfg['leverage']}x | Modal: {cfg['capital_usdt']} USDT")
    print(f"  Margin mode: {cfg['margin_mode']}")

    ok = True

    try:
        bal = client.get_balance()
        print(f"\n  Balance: {bal}")
        if 'USDT' in bal:
            print(f"  USDT: {bal['USDT']:.4f}")
    except Exception as e:
        print(f"  ❌ balance: {e}")
        ok = False

    try:
        insts = client.get_instruments()
        print(f"  Instruments: {len(insts)} pair")
    except Exception as e:
        print(f"  ❌ instruments: {e}")
        ok = False

    try:
        tickers = client.get_tickers_all()
        print(f"  Tickers: {len(tickers)} pair")
    except Exception as e:
        print(f"  ❌ tickers: {e}")
        ok = False

    try:
        raw = client.get_candles('BTCUSDT', limit=100)
        print(f"  BTCUSDT candles: {len(raw)} bar")
    except Exception as e:
        print(f"  ❌ candles: {e}")
        ok = False

    # Fee check
    rt = (cfg['maker_bps'] + cfg['taker_bps'] + 2 * cfg['slippage_bps']) / 10_000
    min_atr = rt * 2 * 1.5
    print(f"\n  Fee roundtrip: {rt:.4%}")
    print(f"  Min ATR% for grid: {min_atr:.4%} (2× fee × 1.5)")
    print(f"  Config MIN_ATR_PCT: {cfg['min_atr_pct']:.4%}")
    if cfg['min_atr_pct'] < min_atr * 0.8:
        print(f"  ⚠️  MIN_ATR_PCT terlalu kecil, cycle bisa rugi fee")

    print(f"\n  {'✅ CONNECTION OK' if ok else '❌ ADA MASALAH'}")
    return ok


# ═══════════════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════════════
def main():
    p = argparse.ArgumentParser()
    p.add_argument('--test', action='store_true')
    p.add_argument('--scan', action='store_true')
    p.add_argument('--once', action='store_true')
    p.add_argument('--loop', action='store_true')
    p.add_argument('--status', action='store_true')
    p.add_argument('--pause', action='store_true')
    p.add_argument('--resume', action='store_true')
    p.add_argument('--close-all', action='store_true')
    p.add_argument('--reset', action='store_true')
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--demo', action='store_true')
    p.add_argument('--live', action='store_true')
    p.add_argument('--interval', type=int, default=None)
    args = p.parse_args()

    if args.interval:
        CFG['poll_interval_sec'] = args.interval

    if args.live:
        CFG['mode'] = 'live'
        dry_run = False
        print("⚠️  LIVE MODE")
    elif args.demo:
        CFG['mode'] = 'demo'
        dry_run = False
        print("MODE: DEMO (paptrading:1)")
    else:
        dry_run = True
        print(f"MODE: DRY-RUN (mode={CFG['mode']})")

    if not (CFG['api_key'] and CFG['secret'] and CFG['passphrase']):
        print("❌ Kredensial tidak lengkap di .env")
        print("   Demo: BITGET_DEMO_KEY/SECRET/PASS")
        print("   Live: BITGET_API_KEY/SECRET_KEY/PASSPHRASE")
        sys.exit(1)

    client = BitgetClient(CFG)

    if args.test:
        sys.exit(0 if test_connection(client, CFG) else 1)

    if args.scan:
        picked, _ = screen_universe(client)
        sys.exit(0 if picked else 1)

    if args.status:
        st = load_state()
        print(json.dumps(st, indent=2, default=str))
        display_positions(client)
        sys.exit(0)

    if args.pause:
        st = load_state()
        st['paused'] = True
        save_state(st)
        print("⏸  PAUSED")
        sys.exit(0)

    if args.resume:
        st = load_state()
        st['paused'] = False
        st['halted'] = False
        st['halted_reason'] = None
        client.telemetry['consec_errors'] = 0
        save_state(st)
        print("▶️  RESUMED")
        sys.exit(0)

    if args.reset:
        if STATE_FILE.exists():
            STATE_FILE.unlink()
        print("🗑  state reset")
        sys.exit(0)

    if args.close_all:
        st = load_state()
        for sym in st.get('symbols', []):
            close_symbol_all(client, sym, dry_run)
        st['symbols'] = []
        save_state(st)
        print("✅ all closed")
        sys.exit(0)

    state = load_state()

    if args.once:
        run_step(client, state, CFG, dry_run)
        print("\n✅ Selesai (--once)")
    elif args.loop:
        print(f"\n🔁 Loop {CFG['poll_interval_sec']}s (Ctrl+C stop)")
        telegram_alert(f"Bot started, mode={'DRY' if dry_run else CFG['mode']}", 'INFO')
        try:
            while True:
                try:
                    state = run_step(client, state, CFG, dry_run)
                except Exception as e:
                    print(f"  ❌ error: {e}")
                    log_journal({'event': 'loop_error', 'error': str(e)})
                time.sleep(CFG['poll_interval_sec'])
        except KeyboardInterrupt:
            print("\n⏹  stop. state di bot_state.json")
            telegram_alert("Bot stopped by user", 'INFO')
    else:
        p.error('Pilih: --test / --scan / --once / --loop / --status / --pause / --resume / --close-all / --reset')


if __name__ == '__main__':
    main()
