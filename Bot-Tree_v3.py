"""
============================================================
BOT-TREE v3 — Hybrid Grid + Trend, Multi-Asset, Bitget UTA v3
============================================================
Single file. Hanya butuh .env. Tidak import file lain.
Dependensi: hanya `requests` (numpy/pandas tidak dipakai).

Fitur :
  - Grid fill sync: deteksi buy fill → place TP sell otomatis
  - Inventory cap enforcement: cancel pending buy saat inventory penuh
  - Trailing stop untuk mode trend
  - Multi-token: SCREENER_MAX_SYMBOLS > 1 sekarang bekerja penuh
  - Per-symbol state isolation
  - Cycle counter & PnL tracking per token

State dipisah per mode (bot_state_dry.json / bot_state_demo.json /
bot_state_live.json) sehingga grid dry-run tidak pernah terbawa ke demo/live.

Usage:
  python Bot-Tree_v3.py --test
  python Bot-Tree_v3.py --scan
  python Bot-Tree_v3.py --scan-full
  python Bot-Tree_v3.py --once --dry-run
  python Bot-Tree_v3.py --once --demo
  python Bot-Tree_v3.py --loop --demo
  python Bot-Tree_v3.py --status
  python Bot-Tree_v3.py --pause / --resume
  python Bot-Tree_v3.py --close-all --demo
  python Bot-Tree_v3.py --reset            (hapus SEMUA file state)
  python Bot-Tree_v3.py --reset --demo     (hapus state demo saja)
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
from datetime import datetime
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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


def credentials_for(mode):
    """Kredensial sesuai mode. Dipanggil ulang di main() kalau --demo/--live
    berbeda dengan MODE di .env (sebelumnya key tidak ikut berganti)."""
    if mode == 'demo':
        return (_env('BITGET_DEMO_KEY', 'BITGET_API_KEY', default=''),
                _env('BITGET_DEMO_SECRET', 'BITGET_SECRET_KEY', 'BITGET_API_SECRET', default=''),
                _env('BITGET_DEMO_PASS', 'BITGET_PASSPHRASE', default=''))
    return (_env('BITGET_API_KEY', default=''),
            _env('BITGET_SECRET_KEY', 'BITGET_API_SECRET', default=''),
            _env('BITGET_PASSPHRASE', default=''))


_K, _S, _P = credentials_for(MODE)

CFG = {
    # Mode & kredensial
    'mode': MODE,
    'base_url': 'https://api.bitget.com',
    'api_key': _K,
    'secret': _S,
    'passphrase': _P,

    # Modal & leverage
    'capital_usdt': _envf('MODAL', 40),
    'leverage': _envi('LEVERAGE', 10),
    'margin_mode': _env('MARGIN_MODE', default='crossed'),

    # Fee
    'maker_bps': _envf('MAKER_BPS', 2),
    'taker_bps': _envf('TAKER_BPS', 6),
    'slippage_bps': _envf('SLIPPAGE_BPS', 3),

    # Timeframe & data
    'granularity': _env('GRANULARITY', default='5m'),
    'candle_limit': _envi('CANDLE_LIMIT', 800),
    'poll_interval_sec': _envi('POLL_INTERVAL', 60),
    'rescan_after_bars': _envi('RESCAN_AFTER_BARS', 8),

    # Screener
    'min_vol24_usdt': _envf('MIN_VOL24_USDT', 50_000_000),
    'max_spread_bps': _envf('MAX_SPREAD_BPS', 5),
    'min_atr_pct': _envf('MIN_ATR_PCT', 0.0084),
    'max_atr_pct': _envf('MAX_ATR_PCT', 0.03),   # 0.03 = 3% (bukan 300%)
  
    'scanner_only_mode': _envb('SCANNER_ONLY_MODE', False),
    'screener_max_symbols': _envi('SCREENER_MAX_SYMBOLS', 99999),
    'screener_blacklist': _env('SCREENER_BLACKLIST', default='').split(','),
    'penyaring_vol_min_usdt': _envf('PENYARING_VOL_MIN_USDT', 50_000_000),
    'penyaring_top_volume': _envi('PENYARING_TOP_VOLUME', 20),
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

    # Grid
    'grid_spacing_atr': _envf('GRID_SPACING_ATR', 2.0),
    'grid_max_levels': _envi('GRID_MAX_LEVELS', 8),
    'near_atr_mult': _envf('NEAR_ATR_MULT', 3.0),
    'range_min_atr': _envf('RANGE_MIN_ATR', 1.5),
    'qty_per_grid_pct': _envf('GRID_QTY_PCT', 0.04),
    'max_inventory_pct': _envf('GRID_MAX_INV', 0.40),

    'hold_mode_override': _env('HOLD_MODE', default='').lower(),  # 'one_way' | 'hedge' | ''

    # Sideways
    'sideways_enabled': _envb('SIDEWAYS_ENABLED', True),
    'sideways_lookback': _envi('SIDEWAYS_LOOKBACK', 200),
    'sideways_min_swings': _envi('SIDEWAYS_MIN_SWINGS', 2),
    'sideways_range_min_atr': _envf('SIDEWAYS_RANGE_MIN_ATR', 1.0),

    # Extreme
    'extreme_body_atr': _envf('EXTREME_BODY_ATR', 3.0),
    'score_min': _envf('SCORE_MIN', 50),

    # Trend & trailing
    'atr_stop_mult': _envf('ATR_STOP_MULT', 2.5),
    'trail_atr_mult': _envf('TRAIL_ATR_MULT', 3.0),
    'trail_enabled': _envb('TRAIL_ENABLED', True),
    'risk_per_trade': _envf('RISK_PER_TRADE', 0.008),
    'exchange_sl': _envb('EXCHANGE_SL', True),            # SL ikut order entry (di exchange)
    'stop_cooldown_bars': _envi('STOP_COOLDOWN_BARS', 6),  # jeda pasang grid setelah stop/emergency
    'tp_min_pct': _envf('TP_MIN_PCT', 0.0015),            # jarak minimal TP dari entry (0.15%)
    'sync_miss_limit': _envi('SYNC_MISS_LIMIT', 3),       # toleransi order belum muncul di history

    # Emergency halt
    'emergency_single_bar_pct': _envf('EMERGENCY_SINGLE_BAR_PCT', 0.20),
    'emergency_use_adaptive': _envb('EMERGENCY_USE_ADAPTIVE', True),
    'emergency_atr_mult': _envf('EMERGENCY_ATR_MULT', 10),
    'emergency_near_liq_dist': _envf('EMERGENCY_NEAR_LIQ_DIST', 0.05),
    'emergency_halt_after': _envb('EMERGENCY_HALT_AFTER', True),

    # Risk
    'max_total_dd': _envf('MAX_DD', 0.20),

    # Feed & HTTP
    'feed_stale_sec': _envf('FEED_STALE_SEC', 60),
    'http_max_retries': _envi('HTTP_MAX_RETRIES', 4),
    'http_backoff_base_sec': _envf('HTTP_BACKOFF_BASE_SEC', 0.5),
    'http_backoff_max_sec': _envf('HTTP_BACKOFF_MAX_SEC', 16.0),

    # Telegram
    'telegram_token': _env('TELEGRAM_TOKEN', default=''),
    'telegram_chat_id': _env('TELEGRAM_CHAT_ID', default=''),
}

# Normalisasi: ATR% harus pecahan (0.03 = 3%). Kalau .env diisi "3" artinya 3%.
for _k in ('min_atr_pct', 'max_atr_pct'):
    if CFG[_k] > 1:
        print(f"⚠ {_k.upper()}={CFG[_k]} terbaca sebagai persen → dipakai {CFG[_k] / 100:.4f}")
        CFG[_k] = CFG[_k] / 100.0

STATE_KINDS = ('dry', 'demo', 'live')
STATE_FILE = Path('bot_state_dry.json')   # di-set ulang oleh use_state_file() di main()
JOURNAL_FILE = Path('bot_journal.jsonl')


def use_state_file(kind):
    """State terpisah per mode: dry-run tidak boleh terbawa ke demo/live."""
    global STATE_FILE
    STATE_FILE = Path(f'bot_state_{kind}.json')


def granularity_to_seconds(granularity: str) -> int:
    g = str(granularity or '5m').strip()
    if not g:
        return 300
    unit = g[-1]
    try:
        val = int(g[:-1])
    except ValueError:
        return 300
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
# HELPER PARSING (sesuai dokumen Bitget UTA v3)
# ═══════════════════════════════════════════════════════════════
def _f(v, default=0.0):
    """float aman: None / '' / teks rusak → default."""
    try:
        if v is None or v == '':
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def _as_list(d):
    """Respons v3 bisa berupa list langsung ATAU {"list": [...], "cursor": ...}
    (open orders, history orders, posisi). Selalu kembalikan list."""
    if d is None:
        return []
    if isinstance(d, list):
        return d
    if isinstance(d, dict):
        v = d.get('list')
        if isinstance(v, list):
            return v
    return []


def fmt_num(x):
    """Angka → string desimal biasa. str(float) bisa jadi '1.2e-05' untuk token
    murah dan itu ditolak exchange."""
    d = Decimal(repr(float(x))).normalize()
    return format(d, 'f')


def to_interval(g):
    """Parameter candle v3 bernama `interval`: 1m 3m 5m 15m 30m 1H 4H 6H 12H 1D."""
    g = str(g or '5m').strip()
    if len(g) < 2:
        return '5m'
    num, unit = g[:-1], g[-1]
    if unit in ('h', 'H'):
        return f'{num}H'
    if unit in ('d', 'D'):
        return f'{num}D'
    return g


def pos_side_of(p):
    return str(p.get('posSide') or p.get('holdSide') or '').lower()


def pos_qty_of(p):
    return abs(_f(p.get('total')) or _f(p.get('available')))


def order_status(o):
    return str(o.get('orderStatus') or '').lower()


def order_exec_qty(o):
    return _f(o.get('cumExecQty'))


def order_avg_price(o):
    return _f(o.get('avgPrice'))


def parse_candles(raw):
    """Baris v3: [ts, open, high, low, close, volume, turnover] → list dict."""
    out = []
    for r in raw or []:
        try:
            out.append({'t': int(r[0]), 'o': float(r[1]), 'h': float(r[2]),
                        'l': float(r[3]), 'c': float(r[4]),
                        'v': float(r[5]) if len(r) > 5 else 0.0})
        except (TypeError, ValueError, IndexError):
            continue
    return out


def new_client_oid():
    return f"bt{int(time.time() * 1000)}{random.randint(100, 999)}"


# ═══════════════════════════════════════════════════════════════
# BITGET CLIENT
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
        self._hold_mode = None          # 'hedge_mode' | 'one_way_mode' | None (belum diketahui)
        self._hold_checked_at = 0.0
        self._inst_cache = {}
        self._inst_ts = 0.0
        self.sl_supported = True        # jadi False kalau exchange menolak parameter SL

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

    # ── Market ──────────────────────────────────────────────────
    def get_instruments(self):
        return _as_list(self._request('GET', '/api/v3/market/instruments',
                                      {'category': 'USDT-FUTURES'}))

    def set_inst_cache(self, inst_map):
        self._inst_cache = inst_map
        self._inst_ts = time.time()

    def get_instrument(self, symbol, max_age=900):
        """Instrumen di-cache 15 menit (sebelumnya di-fetch ulang tiap simbol)."""
        if not self._inst_cache or time.time() - self._inst_ts > max_age:
            self.set_inst_cache({i['symbol']: i for i in self.get_instruments()
                                 if i.get('symbol')})
        return self._inst_cache.get(symbol)

    def get_ticker(self, symbol):
        d = _as_list(self._request('GET', '/api/v3/market/tickers',
                                   {'category': 'USDT-FUTURES', 'symbol': symbol}))
        return d[0] if d else None

    def get_tickers_all(self):
        return _as_list(self._request('GET', '/api/v3/market/tickers',
                                      {'category': 'USDT-FUTURES'}))

    def get_candles(self, symbol, granularity=None, limit=None):
        """Parameter dokumen: `interval` (bukan granularity). Urutan tidak
        dijamin dokumen → selalu diurutkan naik berdasarkan timestamp."""
        interval = to_interval(granularity or self.cfg['granularity'])
        lim = min(int(limit or self.cfg['candle_limit']), 1000)
        d = _as_list(self._request('GET', '/api/v3/market/candles', {
            'category': 'USDT-FUTURES', 'symbol': symbol,
            'interval': interval, 'limit': str(lim),
        }))
        d = [r for r in d if isinstance(r, (list, tuple)) and len(r) >= 5]
        d.sort(key=lambda r: int(r[0]))
        return d

    # ── Account ─────────────────────────────────────────────────
    def get_settings(self):
        d = self._request('GET', '/api/v3/account/settings')
        return d if isinstance(d, dict) else {}

    def hold_mode(self, force=False):
        """'hedge_mode' | 'one_way_mode' | None (gagal dibaca)."""
        if force or self._hold_mode is None or time.time() - self._hold_checked_at > 600:
            try:
                hm = str(self.get_settings().get('holdMode') or '').lower()
                if hm:
                    self._hold_mode = hm
                    self._hold_checked_at = time.time()
            except Exception as e:
                if self._hold_mode is None:
                    print(f"    ⚠ hold mode tidak terbaca ({e}) — dianggap hedge")
        return self._hold_mode

    def is_hedge(self):
       override = self.cfg.get('hold_mode_override', '')
       if override == 'hedge':
           return True
       if override == 'one_way':
           return False
       hm = self.hold_mode()
       return False if hm is None else ('hedge' in hm)

    def get_assets(self):
        d = self._request('GET', '/api/v3/account/assets')
        return d if isinstance(d, dict) else {}

    def get_balance(self):
        """Equity akun (BUKAN available+frozen: margin terpakai tidak boleh
        terbaca sebagai rugi). Return {'USDT': equity, 'USDT_available': ...}."""
        d = self.get_assets()
        result = {}
        eq = _f(d.get('usdtEquity')) or _f(d.get('accountEquity'))
        avail = 0.0
        for a in (d.get('assets') or []):
            if isinstance(a, dict) and str(a.get('coin', '')).upper() == 'USDT':
                if not eq:
                    eq = _f(a.get('equity'))
                avail = _f(a.get('available'))
        if eq > 0:
            result['USDT'] = eq
        if avail > 0:
            result['USDT_available'] = avail
        return result

    def get_positions(self, symbol=None):
        params = {'category': 'USDT-FUTURES'}
        if symbol:
            params['symbol'] = symbol
        return _as_list(self._request('GET', '/api/v3/position/current-position', params))

    def get_open_orders(self, symbol=None):
        params = {'category': 'USDT-FUTURES'}
        if symbol:
            params['symbol'] = symbol
        return _as_list(self._request('GET', '/api/v3/trade/unfilled-orders', params))

    def get_history_orders(self, symbol=None, limit=50):
        """Sengaja TIDAK menelan error: kalau history gagal, sync harus berhenti
        (bukan menganggap semua order 'hilang')."""
        params = {'category': 'USDT-FUTURES', 'limit': str(limit)}
        if symbol:
            params['symbol'] = symbol
        return _as_list(self._request('GET', '/api/v3/trade/history-orders', params))

    def set_leverage(self, symbol, leverage):
        return self._request('POST', '/api/v3/account/set-leverage', body={
            'category': 'USDT-FUTURES', 'symbol': symbol, 'leverage': str(leverage),
        })

    def set_margin_mode(self, symbol, mode='crossed'):
        return self._request('POST', '/api/v3/account/set-margin-mode', body={
            'category': 'USDT-FUTURES', 'symbol': symbol, 'marginMode': mode,
        })

    # ── Orders ──────────────────────────────────────────────────
    def place_order(self, symbol, side, pos_side, order_type, qty,
                    price=None, tif='gtc', reduce_only=False, client_oid=None,
                    stop_loss=None):
        body = {
            'category': 'USDT-FUTURES', 'symbol': symbol,
            'qty': fmt_num(qty), 'side': side,
            'orderType': order_type,
            'reduceOnly': 'yes' if reduce_only else 'no',
        }
        if order_type == 'limit':
            body['timeInForce'] = tif
        # posSide hanya untuk hedge mode; di one-way mode tidak boleh dikirim
        if pos_side and self.is_hedge():
            body['posSide'] = pos_side
        if price is not None:
            body['price'] = fmt_num(price)
        if client_oid:
            body['clientOid'] = client_oid
        if stop_loss and self.sl_supported:
            body['stopLoss'] = fmt_num(stop_loss)

        try:
            return self._request('POST', '/api/v3/trade/place-order', body=body, retryable=False)
        except RuntimeError as e:
            # Kalau yang ditolak adalah parameter SL, ulangi tanpa SL (hanya untuk
            # error API, bukan error jaringan, supaya tidak dobel order).
            if 'stopLoss' not in body or not str(e).startswith('API '):
                raise
            body2 = {k: v for k, v in body.items() if k != 'stopLoss'}
            res = self._request('POST', '/api/v3/trade/place-order', body=body2, retryable=False)
            self.sl_supported = False
            print(f"    ⚠ SL di exchange ditolak ({e}) — dinonaktifkan; "
                  f"proteksi tinggal trailing stop client-side")
            return res

    def cancel_order(self, symbol, order_id):
        return self._request('POST', '/api/v3/trade/cancel-order', body={
            'category': 'USDT-FUTURES', 'symbol': symbol, 'orderId': order_id,
        })

    def cancel_orders(self, symbol, order_ids):
        n = 0
        for oid in order_ids:
            if not oid or str(oid).startswith(('DRY', '?')):
                continue
            try:
                self.cancel_order(symbol, oid)
                n += 1
            except RuntimeError:
                pass
        return n

    def cancel_all(self, symbol):
        try:
            return self._request('POST', '/api/v3/trade/cancel-symbol-order',
                                 body={'category': 'USDT-FUTURES', 'symbol': symbol})
        except RuntimeError:
            for o in self.get_open_orders(symbol):
                try:
                    self.cancel_order(symbol, o.get('orderId'))
                except RuntimeError:
                    pass

    def close_position(self, symbol, pos_side):
        qty = 0.0
        for p in self.get_positions(symbol):
            if p.get('symbol') != symbol or pos_side_of(p) != pos_side:
                continue
            qty = pos_qty_of(p)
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


def is_rwa_inst(inst):
    """isRwa sudah ada di data instrumen (tidak perlu endpoint contracts)."""
    return str(inst.get('isRwa', '')).strip().upper() in ('YES', 'TRUE', '1')


def screen_universe(client):
    print(f"\n[SCAN] granularity={CFG['granularity']}, bars={CFG['candle_limit']}, "
          f"max_symbols={CFG['screener_max_symbols']}")
    insts = client.get_instruments()
    inst_map = {i['symbol']: i for i in insts if i.get('symbol')}
    client.set_inst_cache(inst_map)
    tickers = client.get_tickers_all()
    ticker_map = {t['symbol']: t for t in tickers if t.get('symbol')}

    blacklist = {s.strip().upper() for s in CFG['screener_blacklist'] if s.strip()}
    watchlist = {s.strip().upper() for s in CFG['watchlist'] if s.strip()}

    candidates = []
    stats = {'total': 0, 'stbl': 0, 'bl': 0, 'rwa': 0, 'vol': 0, 'data': 0, 'min': 0}

    # Notional per level = modal × % per grid × leverage (margin × leverage)
    slot_notional = CFG['capital_usdt'] * CFG['qty_per_grid_pct'] * CFG['leverage']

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
        if CFG['exclude_rwa'] and is_rwa_inst(inst) and base not in watchlist:
            stats['rwa'] += 1
            continue

        t = ticker_map.get(symbol)
        if not t:
            stats['data'] += 1
            continue

        # Field ticker v3: turnover24h, bid1Price, ask1Price, lastPrice
        vol24 = _f(t.get('turnover24h'))
        bid = _f(t.get('bid1Price'))
        ask = _f(t.get('ask1Price'))
        last = _f(t.get('lastPrice'))

        if vol24 < CFG['penyaring_vol_min_usdt']:
            stats['vol'] += 1
            continue
        if bid <= 0 or ask <= 0 or last <= 0:
            stats['data'] += 1
            continue

        spread_bps = (ask - bid) / last * 10_000
        if spread_bps > CFG['max_spread_bps']:
            continue

        # Min notional exchange (minOrderAmount, USDT) vs notional per level
        # SETELAH leverage (sebelumnya 5 dibanding margin 1.6 tanpa leverage).
        min_notional = _f(inst.get('minOrderAmount')) or 5.0
        if min_notional > slot_notional * 0.9:
            stats['min'] += 1
            continue
        # Qty per level setelah pembulatan presisi harus > 0 dan >= minOrderQty
        # (token mahal + presisi qty kecil bisa terbulat jadi 0 → order tak pernah terpasang)
        qty_chk = snap_qty(slot_notional / last, inst)
        min_qty = _f(inst.get('minOrderQty'))
        if qty_chk <= 0 or (min_qty and qty_chk < min_qty):
            stats['min'] += 1
            continue

        candidates.append({
            'symbol': symbol, 'base': base, 'last': last,
            'vol24': vol24, 'spread_bps': spread_bps,
        })

    print(f"  Universe: {stats['total']} | stablecoin: {stats['stbl']} | blacklist: {stats['bl']} "
          f"| RWA: {stats['rwa']} | vol rendah: {stats['vol']} | data kosong: {stats['data']} "
          f"| min-notional: {stats['min']}")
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

        candles = parse_candles(raw)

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

def scan_full_report(client):
    """
    Scan FULL universe, return SEMUA token eligible (tidak dibatasi max_symbols).
    Print ranking lengkap untuk validasi filter.
    """
    print(f"\n{'═' * 75}")
    print(f"  FULL SCAN REPORT — semua token eligible")
    print(f"  Granularity: {CFG['granularity']} | Bars: {CFG['candle_limit']}")
    print(f"{'═' * 75}")

    # Temporarily set max_symbols sangat tinggi
    orig_max = CFG['screener_max_symbols']
    CFG['screener_max_symbols'] = 9999

    try:
        picked, analyses = screen_universe(client)
    finally:
        CFG['screener_max_symbols'] = orig_max

    print(f"\n{'─' * 75}")
    print(f"  RANKING LENGKAP ({len(picked)} token)")
    print(f"{'─' * 75}")
    print(f"  {'#':>3} {'Symbol':15s} {'Mode':8s} {'Label':10s} "
          f"{'Score':>6s} {'ATR%':>6s} {'ADX':>5s} {'Vol24(M)':>10s} {'Spread':>7s}")
    print(f"{'─' * 75}")

    for i, sym in enumerate(picked, 1):
        a = analyses.get(sym, {})
        mode = a.get('mode', '?')
        label = a.get('label', '?')
        skor = a.get('final_score', 0)
        atr_pct = a.get('atr_pct', 0) * 100
        adx = a.get('adx', 0)
        vol = a.get('vol24', 0) / 1_000_000
        spread = a.get('spread_bps', 0)

        print(f"  {i:>3} {sym:15s} {mode:8s} {label:10s} "
              f"{skor:>6.1f} {atr_pct:>5.2f}% {adx:>5.1f} "
              f"{vol:>9.1f}M {spread:>6.1f}bps")

    print(f"{'─' * 75}")

    # Summary per mode
    mode_count = {}
    for sym in picked:
        m = analyses.get(sym, {}).get('mode', '?')
        mode_count[m] = mode_count.get(m, 0) + 1

    print(f"\n  Breakdown:")
    for m, count in sorted(mode_count.items()):
        print(f"    {m:10s}: {count:3d} token")

    # Summary per label
    label_count = {}
    for sym in picked:
        lb = analyses.get(sym, {}).get('label', '?')
        label_count[lb] = label_count.get(lb, 0) + 1

    print(f"\n  Label breakdown:")
    for lb, count in sorted(label_count.items()):
        print(f"    {lb:10s}: {count:3d} token")

    print(f"\n{'═' * 75}\n")
    return picked, analyses



# ═══════════════════════════════════════════════════════════════
# STATE (satu file per mode: dry / demo / live)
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
# POSITION DISPLAY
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
            qty = pos_qty_of(p)
            if qty <= 0:
                continue
            open_pos.append({
                'symbol': p.get('symbol', '?'),
                'side': pos_side_of(p) or '?',
                'qty': qty,
                'entry': _f(p.get('avgPrice')),
                'liq': _f(p.get('liquidationPrice')),
                'mark': _f(p.get('markPrice')),
                'upnl': _f(p.get('unrealisedPnl')),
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
              f"entry ${p['entry']:.6g} | liq ${p['liq']:.6g} | "
              f"PnL {pnl_sign}${p['upnl']:.2f}")
    return open_pos


# ═══════════════════════════════════════════════════════════════
# PRECISION & ORDER HELPERS
# ═══════════════════════════════════════════════════════════════
def get_precision(inst):
    """(qty_prec, price_prec) dari quantityPrecision / pricePrecision."""
    qty_prec, price_prec = 3, 2     # fallback saat instrumen tidak ada
    if not inst:
        return qty_prec, price_prec
    try:
        qty_prec = int(inst.get('quantityPrecision'))
    except (TypeError, ValueError):
        pass
    try:
        price_prec = int(inst.get('pricePrecision'))
    except (TypeError, ValueError):
        pass
    return qty_prec, price_prec


def _snap(v, prec, step=None, rounding=ROUND_HALF_UP):
    d = Decimal(repr(float(v)))
    st = Decimal(str(step)) if step not in (None, '') else None
    # Hanya pakai step jika LEBIH HALUS dari presisi (step ≤ 10^-prec)
    if st is not None and st > 0 and st <= Decimal(1).scaleb(-prec):
        n = (d / st).to_integral_value(rounding=rounding)
        if n * st > 0:
            d = n * st
    return float(d.quantize(Decimal(1).scaleb(-prec), rounding=rounding))


def snap_price(price, inst):
    _, pp = get_precision(inst)
    return _snap(price, pp, (inst or {}).get('priceMultiplier'), ROUND_HALF_UP)


def snap_qty(qty, inst):
    """Qty dibulatkan KE BAWAH (membulatkan ke atas bisa melebihi posisi/margin)."""
    qp, _ = get_precision(inst)
    return _snap(qty, qp, (inst or {}).get('quantityMultiplier'), ROUND_DOWN)


def exec_order(client, symbol, side, pos_side, order_type, qty, price=None,
               reduce_only=False, dry_run=True, inst=None, stop_loss=None,
               client_oid=None):
    """Kirim order. Return dict (selalu berisi 'orderId') atau None kalau gagal/skip."""
    qty_r = snap_qty(qty, inst)
    if qty_r <= 0:
        print(f"    ⚠ skip {symbol}: qty {qty:.8g} → 0 setelah pembulatan")
        return None

    price_r = snap_price(price, inst) if price else None
    sl_r = snap_price(stop_loss, inst) if stop_loss else None

    min_qty = _f((inst or {}).get('minOrderQty'))
    if min_qty and qty_r < min_qty:
        print(f"    ⚠ skip {symbol}: qty {qty_r} < minOrderQty {min_qty}")
        return None
    if price_r and not reduce_only:
        min_amt = _f((inst or {}).get('minOrderAmount'))
        if min_amt and qty_r * price_r < min_amt:
            print(f"    ⚠ skip {symbol}: notional {qty_r * price_r:.2f} < minOrderAmount {min_amt}")
            return None

    price_str = f'@{fmt_num(price_r)}' if price_r else ''
    sl_str = f' SL={fmt_num(sl_r)}' if sl_r else ''
    print(f"    → {order_type.upper()} {side.upper()} {symbol} qty={fmt_num(qty_r)} {price_str}"
          f"{sl_str}{' reduceOnly' if reduce_only else ''}")

    if dry_run:
        return {'dry_run': True,
                'orderId': f"DRY-{int(time.time() * 1000)}-{random.randint(0, 999)}"}

    try:
        res = client.place_order(symbol, side, pos_side, order_type, qty_r,
                                 price=price_r, reduce_only=reduce_only,
                                 client_oid=client_oid, stop_loss=sl_r)
    except Exception as e:
        print(f"    ❌ ORDER REJECT: {e}")
        log_journal({'event': 'order_reject', 'symbol': symbol,
                     'side': side, 'qty': qty_r, 'error': str(e)})
        telegram_alert(f"ORDER REJECT {symbol} {side}: {e}", 'WARN')
        return None

    res = dict(res) if isinstance(res, dict) else {}
    # order_id diambil LANGSUNG dari respons place-order (bukan dicocokkan lewat harga)
    if not res.get('orderId') and client_oid:
        res['orderId'] = _resolve_order_id(client, symbol, client_oid) or f'?{client_oid}'
    return res


def _resolve_order_id(client, symbol, client_oid):
    """Cadangan bila respons place-order tidak membawa orderId: cari by clientOid."""
    time.sleep(0.5)
    try:
        for o in client.get_open_orders(symbol):
            if o.get('clientOid') == client_oid:
                return o.get('orderId')
        for o in client.get_history_orders(symbol, limit=20):
            if o.get('clientOid') == client_oid:
                return o.get('orderId')
    except Exception:
        pass
    return None


def close_symbol_all(client, symbol, dry_run=True):
    print(f"  🔴 CLOSE ALL {symbol}")
    if not dry_run:
        try:
            client.cancel_all(symbol)
        except Exception as e:
            print(f"    ⚠ cancel_all: {e}")
    for side in ('long', 'short'):
        try:
            if not dry_run:
                client.close_position(symbol, side)
            else:
                print(f"    [DRY] close {side}")
        except Exception as e:
            print(f"    ⚠ close {side}: {e}")


def reset_symbol_state(state, symbol, cooldown_bars=None):
    """Bersihkan state grid/trailing simbol (setelah emergency close / kill switch)
    dan beri jeda sebelum grid baru boleh dipasang."""
    ss = state.setdefault('sym_state', {}).setdefault(symbol, {})
    ss['grid'] = None
    ss['grid_mode'] = None
    ss['trend'] = {}
    ss['has_position'] = False
    bars = CFG['stop_cooldown_bars'] if cooldown_bars is None else cooldown_bars
    ss['cooldown_until'] = time.time() + bars * granularity_to_seconds(CFG['granularity'])


def emergency_close(client, state, symbol, dry_run):
    close_symbol_all(client, symbol, dry_run)
    reset_symbol_state(state, symbol)


def all_managed_symbols(client, state, positions=None, with_orders=True):
    """Semua simbol yang masih punya sesuatu: daftar aktif, grid aktif, posisi,
    atau order terbuka di exchange. Dipakai rescan, kill switch, --close-all."""
    syms = set(state.get('symbols', []))
    for s, ss in (state.get('sym_state') or {}).items():
        if grid_is_active(ss.get('grid')):
            syms.add(s)
    try:
        pos = positions if positions is not None else client.get_positions()
        for p in pos:
            if pos_qty_of(p) > 0 and p.get('symbol'):
                syms.add(p['symbol'])
    except Exception as e:
        print(f"    ⚠ baca posisi: {e}")
    if with_orders:
        try:
            for o in client.get_open_orders():
                if o.get('symbol'):
                    syms.add(o['symbol'])
        except Exception as e:
            print(f"    ⚠ baca open orders: {e}")
    return syms

# ═══════════════════════════════════════════════════════════════
# GRID STATE — struktur per simbol
# ═══════════════════════════════════════════════════════════════
FILLED_STATES = ('filled', 'partially_filled', 'partial_filled', 'canceled', 'cancelled')


def make_level(price, order_id=None, client_oid=None):
    return {'price': price, 'order_id': order_id, 'client_oid': client_oid,
            'filled': False, 'filled_qty': 0.0, 'fill_price': None,
            'filled_at': None, 'miss': 0, 'tp_fail': 0, 'fail': 0}


def new_grid_state(mode, buy_levels, sell_levels, hl, hh, mid, atr_v=0.0):
    """State grid baru untuk 1 simbol. buy_levels / sell_levels = list make_level()."""
    return {
        'mode': mode,  # 'tren' | 'netral'
        'buy_levels': buy_levels,
        'sell_levels': sell_levels,
        'tp_levels': [],  # TP aktif dari level yang sudah filled
        'range_low': hl,
        'range_high': hh,
        'mid': mid,
        'atr': atr_v,
        'created_at': datetime.now().isoformat(),
        'cycles_completed': 0,
        'total_pnl': 0.0,
        'flat_miss': {'long': 0, 'short': 0},
    }


def _entry_lists(grid):
    return (('long', grid.setdefault('buy_levels', [])),
            ('short', grid.setdefault('sell_levels', [])))


def grid_is_active(grid):
    """Grid dianggap aktif hanya kalau ada order entry live, level terisi, atau
    TP. Grid dengan 0 order TIDAK aktif (sebelumnya memblokir simbol selamanya)."""
    if not grid:
        return False
    for _, levels in _entry_lists(grid):
        for lvl in levels:
            if lvl.get('order_id') or lvl.get('filled'):
                return True
    return bool(grid.get('tp_levels'))


def grid_has_inventory(grid):
    if not grid:
        return False
    for _, levels in _entry_lists(grid):
        if any(l.get('filled') for l in levels):
            return True
    return bool(grid.get('tp_levels'))


def grid_inventory_value(grid):
    """Total notional posisi yang sedang terbuka (level filled)."""
    total = 0.0
    for _, levels in _entry_lists(grid):
        for lvl in levels:
            if lvl.get('filled'):
                total += (lvl.get('fill_price') or lvl['price']) * lvl.get('filled_qty', 0)
    return total


def max_inventory_value(cfg):
    return cfg['capital_usdt'] * cfg['leverage'] * cfg['max_inventory_pct']


def reset_level(lvl):
    lvl.update(order_id=None, client_oid=None, filled=False, filled_qty=0.0,
               fill_price=None, filled_at=None, miss=0, tp_fail=0)


# ═══════════════════════════════════════════════════════════════
# GRID PLACEMENT
# ═══════════════════════════════════════════════════════════════
def place_entry(client, symbol, kind, price, atr_v, cfg, inst, dry_run):
    """Pasang 1 order entry limit. kind: 'long' (buy) | 'short' (sell).
    Return (order_id | None, client_oid). order_id diambil dari respons exchange."""
    slot_value = cfg['capital_usdt'] * cfg['qty_per_grid_pct']
    qty = (slot_value * cfg['leverage']) / price
    if kind == 'long':
        side, sl = 'buy', price - cfg['atr_stop_mult'] * atr_v
    else:
        side, sl = 'sell', price + cfg['atr_stop_mult'] * atr_v
    if not cfg['exchange_sl'] or atr_v <= 0 or sl <= 0:
        sl = None
    coid = new_client_oid()
    r = exec_order(client, symbol, side, kind, 'limit', qty, price,
                   dry_run=dry_run, inst=inst, stop_loss=sl, client_oid=coid)
    if r is None:
        return None, coid
    return r.get('orderId'), coid


def place_grid_orders(client, symbol, analysis, cfg, inst, dry_run=True):
    """
    - tren arah 1  : buy limit di bawah (grid long)
    - tren arah -1 : sell limit di atas (grid short)
    - netral       : dua arah (hanya bisa di HEDGE mode)

    Return: (grid_state, n_orders_placed)
    """
    mode = analysis['mode']
    arah = analysis['arah_trade']
    harga = analysis['harga']
    hl, hh, mid = analysis['HL'], analysis['HH'], analysis['mid']
    atr_v = analysis['atr']

    specs = []  # (kind, price)
    if mode == 'tren':
        if arah > 0:
            specs += [('long', px) for _, px in build_grid(1, harga, hl, hh, atr_v)]
        else:
            specs += [('short', px) for _, px in build_grid(-1, harga, hl, hh, atr_v)]
    elif mode == 'netral':
        if not client.is_hedge():
            print("    ⛔ Mode netral butuh HEDGE mode (long & short bersamaan), "
                  "akun masih ONE-WAY — aktifkan Hedge Mode di Bitget. Dilewati.")
            return new_grid_state(mode, [], [], hl, hh, mid, atr_v), 0
        specs += [('long', px) for _, px in build_grid(1, harga, hl, hh, atr_v, batas_atas=hh)]
        specs += [('short', px) for _, px in build_grid(-1, harga, hl, hh, atr_v, batas_bawah=hl)]

    buy_levels, sell_levels, n_placed = [], [], 0
    for kind, price in specs:
        oid, coid = place_entry(client, symbol, kind, price, atr_v, cfg, inst, dry_run)
        lvl = make_level(price, oid, coid)
        if oid:
            n_placed += 1
        else:
            lvl['fail'] = 1
        (buy_levels if kind == 'long' else sell_levels).append(lvl)

    print(f"    📊 GRID {mode.upper()} placed: "
          f"{sum(1 for l in buy_levels if l['order_id'])} buy + "
          f"{sum(1 for l in sell_levels if l['order_id'])} sell")

    return new_grid_state(mode, buy_levels, sell_levels, hl, hh, mid, atr_v), n_placed


def replenish_grid(client, symbol, sym_state, analysis, cfg, inst, dry_run=True):
    """Pasang ulang level yang kosong (setelah cycle selesai / order dibatalkan),
    selama harga masih di sisi yang benar dan inventory belum penuh."""
    grid = sym_state.get('grid')
    if not grid or dry_run:
        return 0
    if time.time() < sym_state.get('cooldown_until', 0):
        return 0
    if grid_inventory_value(grid) >= max_inventory_value(cfg) * 0.90:
        return 0
    if grid.get('mode') == 'netral' and not client.is_hedge():
        return 0

    harga = analysis['harga']
    atr_v = grid.get('atr') or analysis['atr']
    n = 0
    for kind, levels in _entry_lists(grid):
        for lvl in levels:
            if lvl.get('order_id') or lvl.get('filled') or lvl.get('fail', 0) >= 3:
                continue
            # limit buy harus di bawah harga, limit sell di atas (hindari jadi taker)
            if kind == 'long' and lvl['price'] >= harga:
                continue
            if kind == 'short' and lvl['price'] <= harga:
                continue
            oid, coid = place_entry(client, symbol, kind, lvl['price'], atr_v,
                                    cfg, inst, dry_run)
            if oid:
                lvl['order_id'], lvl['client_oid'], lvl['miss'], lvl['fail'] = oid, coid, 0, 0
                n += 1
            else:
                lvl['fail'] = lvl.get('fail', 0) + 1
    if n:
        print(f"    ♻️  Grid dipasang ulang: {n} order")
        log_journal({'event': 'grid_replenish', 'symbol': symbol, 'orders': n})
    return n


# ═══════════════════════════════════════════════════════════════
# TAKE PROFIT
# ═══════════════════════════════════════════════════════════════
def calculate_tp_price(entry_price, grid, is_long=True):
    """
    TP sesuai rencana strategi: level grid BERIKUTNYA searah profit; kalau tidak
    ada → batas range (HH untuk long, HL untuk short; mode netral: mid dulu).
    Jarak minimal tp_min_pct dari entry supaya TP menutup fee.
    Cadangan terakhir: entry ± grid_spacing_atr × ATR.
    """
    min_pct = CFG['tp_min_pct']
    levels = sorted({l['price'] for _, ls in _entry_lists(grid) for l in ls})
    hh, hl, mid = grid.get('range_high'), grid.get('range_low'), grid.get('mid')
    netral = grid.get('mode') == 'netral'
    atr_v = grid.get('atr') or 0.0

    if is_long:
        floor_px = entry_price * (1 + min_pct)
        cands = [p for p in levels if p >= floor_px]
        if cands:
            return min(cands)
        extra = ([mid] if (netral and mid) else []) + ([hh] if hh else [])
        extra = [p for p in extra if p >= floor_px]
        if extra:
            return min(extra)
        if atr_v > 0:
            return entry_price + CFG['grid_spacing_atr'] * atr_v
        return entry_price * (1 + max(min_pct, 0.01))

    ceil_px = entry_price * (1 - min_pct)
    cands = [p for p in levels if p <= ceil_px]
    if cands:
        return max(cands)
    extra = ([mid] if (netral and mid) else []) + ([hl] if hl else [])
    extra = [p for p in extra if 0 < p <= ceil_px]
    if extra:
        return max(extra)
    if atr_v > 0:
        return max(entry_price - CFG['grid_spacing_atr'] * atr_v, entry_price * 0.5)
    return entry_price * (1 - max(min_pct, 0.01))


# ═══════════════════════════════════════════════════════════════
# GRID FILL SYNC
# ═══════════════════════════════════════════════════════════════
def _place_tp(client, symbol, grid, kind, lvl, cfg, inst, dry_run):
    entry_px = lvl.get('fill_price') or lvl['price']
    tp_price = calculate_tp_price(entry_px, grid, is_long=(kind == 'long'))
    side = 'sell' if kind == 'long' else 'buy'
    r = exec_order(client, symbol, side, kind, 'limit', lvl['filled_qty'], tp_price,
                   reduce_only=True, dry_run=dry_run, inst=inst,
                   client_oid=new_client_oid())
    if r is None:
        lvl['tp_fail'] = lvl.get('tp_fail', 0) + 1
        print(f"    ⚠ TP gagal untuk {kind.upper()} @ {lvl['price']:.6g} "
              f"(percobaan {lvl['tp_fail']})")
        return False
    grid['tp_levels'].append({
        'level_price': lvl['price'], 'entry_price': entry_px,
        'entry_order_id': lvl.get('order_id'), 'tp_price': tp_price,
        'qty': lvl['filled_qty'], 'side': kind, 'order_id': r.get('orderId'),
        'miss': 0, 'created_at': datetime.now().isoformat(),
    })
    log_journal({'event': f'grid_{kind}_filled', 'symbol': symbol,
                 'price': entry_px, 'tp': tp_price, 'qty': lvl['filled_qty']})
    return True


def sync_grid_fills(client, symbol, sym_state, cfg, inst, dry_run=True):
    """
    Sync state grid dengan kondisi aktual exchange.
    - Entry filled → pasang TP (reduce-only)
    - TP filled    → cycle selesai, level dikosongkan (lalu dipasang ulang)
    - Posisi sisi itu sudah hilang (SL/likuidasi/close manual) → bersihkan
    - Inventory cap tercapai → batalkan entry yang masih pending

    Return: (sym_state, cycles_completed_this_sync)
    """
    grid = sym_state.get('grid')
    if not grid or dry_run:   # dry-run tidak punya order sungguhan untuk disinkronkan
        return sym_state, 0

    # Urutan fetch penting: posisi PALING AKHIR supaya tidak lebih basi dari history
    try:
        open_orders = client.get_open_orders(symbol)
        history = client.get_history_orders(symbol, limit=100)
        positions = client.get_positions(symbol)
    except Exception as e:
        print(f"    ⚠ sync fetch gagal: {e}")
        return sym_state, 0

    open_ids = {o.get('orderId') for o in open_orders if o.get('orderId')}
    history_map = {h.get('orderId'): h for h in history if h.get('orderId')}
    miss_limit = cfg['sync_miss_limit']

    pos_qty = {'long': 0.0, 'short': 0.0}
    unknown_side = False
    for p in positions:
        if p.get('symbol') not in (None, symbol):
            continue
        q = pos_qty_of(p)
        s = pos_side_of(p)
        if q > 0 and s in pos_qty:
            pos_qty[s] += q
        elif q > 0:
            unknown_side = True

    cycles = 0
    grid.setdefault('tp_levels', [])
    grid.setdefault('flat_miss', {'long': 0, 'short': 0})

    # ═══ 1. DETEKSI FILL ENTRY ═══
    for kind, levels in _entry_lists(grid):
        for lvl in levels:
            oid = lvl.get('order_id')
            if not oid or lvl.get('filled'):
                continue
            if oid in open_ids:
                lvl['miss'] = 0
                continue  # masih pending

            hist = history_map.get(oid)
            if not hist:
                # Bisa jadi history belum terupdate → tunggu beberapa sync dulu
                lvl['miss'] = lvl.get('miss', 0) + 1
                if lvl['miss'] >= miss_limit:
                    print(f"    ⚠ {kind.upper()} {str(oid)[:8]} hilang tanpa history — reset level")
                    lvl.update(order_id=None, client_oid=None, miss=0)
                continue

            lvl['miss'] = 0
            status = order_status(hist)
            exec_qty = order_exec_qty(hist)

            if status in FILLED_STATES and exec_qty > 0:
                # filled / partially_filled / dibatalkan setelah terisi sebagian
                lvl['filled'] = True
                lvl['filled_qty'] = exec_qty
                lvl['fill_price'] = order_avg_price(hist) or lvl['price']
                lvl['filled_at'] = datetime.now().isoformat()
                print(f"    🟢 {kind.upper()} filled: {lvl['fill_price']:.6g} qty={exec_qty:.6g}")
            elif status in ('canceled', 'cancelled'):
                print(f"    ⚪ {kind.upper()} canceled: {lvl['price']:.6g}")
                lvl.update(order_id=None, client_oid=None)

    # ═══ 2. PASANG TP untuk level terisi yang belum punya TP (juga retry TP gagal) ═══
    for kind, levels in _entry_lists(grid):
        for lvl in levels:
            if not lvl.get('filled') or lvl.get('tp_fail', 0) >= 5:
                continue
            if any(tp.get('level_price') == lvl['price'] and tp.get('side') == kind
                   for tp in grid['tp_levels']):
                continue
            _place_tp(client, symbol, grid, kind, lvl, cfg, inst, dry_run)

    # ═══ 3. CEK TP ═══
    remaining_tp = []
    for tp in grid['tp_levels']:
        oid = tp.get('order_id')
        side = tp.get('side', 'long')
        levels = grid.get('buy_levels') if side == 'long' else grid.get('sell_levels')
        lvl = next((l for l in (levels or []) if l['price'] == tp.get('level_price')), None)

        if oid and oid in open_ids:
            tp['miss'] = 0
            remaining_tp.append(tp)
            continue

        hist = history_map.get(oid) if oid else None
        if not hist:
            tp['miss'] = tp.get('miss', 0) + 1
            if tp['miss'] >= miss_limit:
                print(f"    ⚠ TP {str(oid)[:8]} hilang tanpa history — dipasang ulang")
                # level tetap 'filled' → langkah 2 memasang TP lagi di sync berikutnya
            else:
                remaining_tp.append(tp)
            continue

        status = order_status(hist)
        exec_qty = order_exec_qty(hist)

        if status in FILLED_STATES and exec_qty > 0:
            exit_px = order_avg_price(hist) or tp['tp_price']
            if side == 'long':
                pnl_gross = (exit_px - tp['entry_price']) * exec_qty
            else:
                pnl_gross = (tp['entry_price'] - exit_px) * exec_qty
            # entry & TP sama-sama limit → fee maker di dua sisi
            fee_est = (tp['entry_price'] + exit_px) * exec_qty * (cfg['maker_bps'] / 10_000)
            net_pnl = pnl_gross - fee_est
            grid['total_pnl'] = grid.get('total_pnl', 0.0) + net_pnl
            sisa = tp['qty'] - exec_qty

            if sisa > tp['qty'] * 0.01:
                # TP terisi sebagian lalu berhenti: sisa posisi dapat TP baru
                print(f"    🔵 TP partial {side}: {exec_qty:.6g}/{tp['qty']:.6g} "
                      f"PnL=${net_pnl:+.4f}")
                if lvl:
                    lvl['filled_qty'] = sisa
                    lvl['tp_fail'] = 0
                continue

            print(f"    🔵 TP filled: {side} entry={tp['entry_price']:.6g} "
                  f"exit={exit_px:.6g} PnL=${net_pnl:+.4f}")
            cycles += 1
            grid['cycles_completed'] = grid.get('cycles_completed', 0) + 1
            log_journal({
                'event': 'grid_cycle_complete', 'symbol': symbol,
                'side': side, 'entry': tp['entry_price'], 'exit': exit_px,
                'qty': exec_qty, 'pnl_gross': round(pnl_gross, 6),
                'fee_est': round(fee_est, 6), 'pnl_net': round(net_pnl, 6),
            })
            telegram_alert(
                f"✅ Grid cycle {symbol} {side}: {net_pnl:+.4f} USDT "
                f"({tp['entry_price']:.6g}→{exit_px:.6g})", 'OK')
            if lvl:
                reset_level(lvl)   # level kosong → replenish_grid memasangnya lagi

        elif status in ('canceled', 'cancelled'):
            # TP dibatalkan, posisi (kalau masih ada) harus tetap dilindungi:
            # level dibiarkan 'filled' sehingga TP baru dipasang di langkah 2.
            print(f"    ⚪ TP canceled: {tp['tp_price']:.6g} — akan dipasang ulang")
        else:
            remaining_tp.append(tp)

    grid['tp_levels'] = remaining_tp

    # ═══ 4. REKONSILIASI: posisi sisi itu sudah hilang (SL exchange / likuidasi / manual) ═══
    if not unknown_side:
        for kind, levels in _entry_lists(grid):
            has_state = (any(l.get('filled') for l in levels)
                         or any(tp.get('side') == kind for tp in grid['tp_levels']))
            if has_state and pos_qty[kind] <= 0:
                grid['flat_miss'][kind] = grid['flat_miss'].get(kind, 0) + 1
                if grid['flat_miss'][kind] >= 2:   # 2x berturut-turut → bukan sekadar telat update
                    print(f"    🧹 Posisi {kind.upper()} sudah tidak ada (SL/likuidasi/manual) "
                          f"— bersihkan TP & level")
                    tp_ids = [tp.get('order_id') for tp in grid['tp_levels']
                              if tp.get('side') == kind and tp.get('order_id') in open_ids]
                    client.cancel_orders(symbol, tp_ids)
                    grid['tp_levels'] = [tp for tp in grid['tp_levels'] if tp.get('side') != kind]
                    for lvl in levels:
                        if lvl.get('filled'):
                            reset_level(lvl)
                    grid['flat_miss'][kind] = 0
                    log_journal({'event': 'grid_side_flat', 'symbol': symbol, 'side': kind})
            else:
                grid['flat_miss'][kind] = 0

    # ═══ 5. INVENTORY CAP ═══
    inv_value = grid_inventory_value(grid)
    max_inv = max_inventory_value(cfg)
    if inv_value >= max_inv * 0.90:
        print(f"    🛡 Inventory cap: {inv_value:.2f} / {max_inv:.2f} — cancel entry pending")
        for kind, levels in _entry_lists(grid):
            for lvl in levels:
                oid = lvl.get('order_id')
                if oid and not lvl.get('filled') and oid in open_ids:
                    client.cancel_orders(symbol, [oid])
                    print(f"    ⚪ Cancel pending {kind.upper()} @ {lvl['price']:.6g}")
                    log_journal({'event': 'inventory_cap_cancel', 'symbol': symbol,
                                 'price': lvl['price'], 'order_id': oid})
                    lvl.update(order_id=None, client_oid=None)

    sym_state['grid'] = grid
    return sym_state, cycles


# ═══════════════════════════════════════════════════════════════
# TRAILING STOP
# ═══════════════════════════════════════════════════════════════
def stop_out_side(client, symbol, sym_state, side, dry_run=True):
    """Tutup 1 sisi dengan benar: batalkan TP & entry pending sisi itu DULU
    (TP reduce-only menahan qty posisi), baru market close, lalu bersihkan
    state grid sisi itu dan beri cooldown."""
    grid = sym_state.get('grid') or {}
    levels = grid.get('buy_levels') if side == 'long' else grid.get('sell_levels')

    ids = [tp.get('order_id') for tp in grid.get('tp_levels', [])
           if tp.get('side') == side and tp.get('order_id')]
    ids += [l.get('order_id') for l in (levels or [])
            if l.get('order_id') and not l.get('filled')]

    if not dry_run:
        client.cancel_orders(symbol, ids)
        try:
            client.close_position(symbol, side)
        except Exception as e:
            print(f"    ⚠ close {side}: {e}")
    else:
        print(f"    [DRY] cancel {len(ids)} order + close {side}")

    for lvl in (levels or []):
        reset_level(lvl)
    if grid:
        grid['tp_levels'] = [tp for tp in grid.get('tp_levels', []) if tp.get('side') != side]
    sym_state['cooldown_until'] = (time.time() + CFG['stop_cooldown_bars']
                                   * granularity_to_seconds(CFG['granularity']))


def update_trailing_stop(client, symbol, analysis, sym_state, cfg, inst, dry_run=True):
    """
    Trailing stop per SISI (long & short punya state sendiri di sym_state['trend']).
    Stop client-side dicek tiap putaran; stop keras tambahan ada di exchange
    (SL ikut order entry, lihat place_entry).
    """
    trend = sym_state.get('trend')
    if not isinstance(trend, dict) or 'side' in trend:   # format lama → buang
        trend = {}
    sym_state['trend'] = trend

    try:
        positions = client.get_positions(symbol)
    except Exception:
        return sym_state

    open_sides = {}
    any_pos = False
    for p in positions:
        if p.get('symbol') not in (None, symbol):
            continue
        qty = pos_qty_of(p)
        if qty <= 0:
            continue
        any_pos = True
        side = pos_side_of(p)
        if side in ('long', 'short'):
            open_sides[side] = {'qty': qty, 'entry': _f(p.get('avgPrice')),
                                'mark': _f(p.get('markPrice'))}
    sym_state['has_position'] = any_pos

    for side in ('long', 'short'):
        if side not in open_sides:
            trend.pop(side, None)   # posisi sisi itu tutup → reset trailing sisi itu

    if not cfg['trail_enabled']:
        return sym_state
    atr_v = analysis.get('atr', 0)
    if atr_v <= 0:
        return sym_state

    trail_dist = cfg['trail_atr_mult'] * atr_v
    for side, info in open_sides.items():
        entry, qty = info['entry'], info['qty']
        if entry <= 0:
            continue
        curr = info['mark'] or analysis['harga']
        prev_stop = (trend.get(side) or {}).get('stop', 0)

        if side == 'long':
            new_stop = max(prev_stop, curr - trail_dist, entry - cfg['atr_stop_mult'] * atr_v)
            hit = curr <= new_stop
            pnl = (curr - entry) * qty
        else:
            new_stop = min(prev_stop if prev_stop > 0 else float('inf'),
                           curr + trail_dist, entry + cfg['atr_stop_mult'] * atr_v)
            hit = curr >= new_stop
            pnl = (entry - curr) * qty

        if hit:
            print(f"    🔴 TRAILING STOP {side.upper()} hit @ {curr:.6g} (stop {new_stop:.6g})")
            stop_out_side(client, symbol, sym_state, side, dry_run)
            log_journal({'event': 'trail_stop_hit', 'symbol': symbol, 'side': side,
                         'entry': entry, 'exit': curr, 'pnl': round(pnl, 4)})
            telegram_alert(f"🔴 Trail stop {symbol} {side.upper()}: {pnl:+.2f} USDT", 'WARN')
            trend.pop(side, None)
            continue

        if new_stop != prev_stop:
            arrow = '📈' if side == 'long' else '📉'
            print(f"    {arrow} Trail stop {side.upper()}: {prev_stop:.6g} → {new_stop:.6g}")
            trend[side] = {'stop': new_stop, 'entry': entry, 'qty': qty}

    return sym_state

# ═══════════════════════════════════════════════════════════════
# EMERGENCY CHECK
# ═══════════════════════════════════════════════════════════════
def check_emergency_bar(candles):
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


def check_emergency_trend_flip(client, held_positions):
    """Trend berbalik melawan posisi aktif. held_positions = posisi mentah (qty>0)."""
    actions = []
    analysis_cache = {}
    for p in held_positions:
        sym = p.get('symbol')
        side = pos_side_of(p)
        if not sym or side not in ('long', 'short'):
            continue
        try:
            if sym not in analysis_cache:
                raw = client.get_candles(sym, limit=CFG['candle_limit'])
                candles = parse_candles(raw)
                analysis_cache[sym] = analyze_token(candles) if len(candles) >= 100 else None
            analysis = analysis_cache[sym]
            if not analysis:
                continue
            arah_new = analysis['arah']
            if side == 'long' and arah_new == -1:
                actions.append({'symbol': sym, 'side': side, 'reason': 'trend_flip_bearish'})
            elif side == 'short' and arah_new == 1:
                actions.append({'symbol': sym, 'side': side, 'reason': 'trend_flip_bullish'})
        except Exception:
            continue
    return actions


# ═══════════════════════════════════════════════════════════════
# RUN STEP — MAIN LOOP
# ═══════════════════════════════════════════════════════════════
def run_step(client, state, cfg, dry_run):
    kind = 'dry' if dry_run else cfg['mode']
    print(f"\n{'═' * 65}")
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] STEP  (mode={'DRY' if dry_run else cfg['mode'].upper()})")

    # Pengaman: state hasil mode lain (mis. file lama bot_state.json yang dipakai
    # bersama) tidak boleh dianggap "grid sudah aktif".
    if state.get('run_kind') and state['run_kind'] != kind:
        print(f"  ⚠ State berasal dari mode '{state['run_kind']}', sekarang '{kind}' — state grid dibuang")
        for k in ('symbols', 'picked', 'sym_state', 'analyses', 'last_scan_ts', 'peak_equity'):
            state.pop(k, None)
    state['run_kind'] = kind

    if state.get('paused'):
        print("  ⏸  PAUSED")
        return state

    if state.get('halted'):
        print(f"  ⏸  HALTED ({state.get('halted_reason', '?')}) — jalankan --resume")
        display_positions(client)
        return state

    # ═══ 1. EMERGENCY CHECK ═══
    print("\n  [EMERGENCY CHECK]")
    try:
        positions_raw = client.get_positions()
    except Exception as e:
        print(f"  ⚠ get_positions gagal ({e}) — step dilewati")
        return state
    held_positions = [p for p in positions_raw if pos_qty_of(p) > 0]

    flips = check_emergency_trend_flip(client, held_positions)
    if flips:
        for f in flips:
            print(f"    🚨 TREND FLIP: {f['symbol']} {f['side']} — {f['reason']}")
            emergency_close(client, state, f['symbol'], dry_run)
            log_journal({'event': 'emergency_trend_flip', **f})
            telegram_alert(f"🚨 TREND FLIP {f['symbol']} {f['side']}", 'CRIT')
        if cfg['emergency_halt_after']:
            state['halted'] = True
            state['halted_reason'] = 'trend_flip'
            save_state(state)
            return state

    flipped = {f['symbol'] for f in flips}
    for sym in sorted({p['symbol'] for p in held_positions if p.get('symbol')} - flipped):
        try:
            candles = parse_candles(client.get_candles(sym, limit=100))
            if len(candles) < 2:
                continue
            crash = check_emergency_bar(candles)
            if crash:
                print(f"    🚨 BAR CRASH {sym}: {crash['bar_return']:.2%}")
                emergency_close(client, state, sym, dry_run)
                log_journal({'event': 'emergency_bar_crash', 'symbol': sym, **crash})
                telegram_alert(f"🚨 BAR CRASH {sym}: {crash['bar_return']:.2%}", 'CRIT')
                if cfg['emergency_halt_after']:
                    state['halted'] = True
                    state['halted_reason'] = 'single_bar_crash'
                    save_state(state)
                    return state
        except Exception:
            continue

    current_positions = display_positions(client)
    risky = check_emergency_liq(current_positions)
    if risky:
        for r in risky:
            print(f"    🚨 NEAR LIQ {r['symbol']} {r['side']} dist={r['liq_dist']:.2%}")
            emergency_close(client, state, r['symbol'], dry_run)
            log_journal({'event': 'emergency_near_liq',
                         'symbol': r['symbol'], 'side': r['side'],
                         'liq_dist': r['liq_dist']})
            telegram_alert(f"🚨 NEAR LIQ {r['symbol']} {r['liq_dist']:.2%}", 'CRIT')

    # ═══ 2. EQUITY & DRAWDOWN (equity akun dari /account/assets) ═══
    total_eq = None
    try:
        total_eq = client.get_balance().get('USDT')
    except Exception as e:
        print(f"\n  ⚠ equity tidak terbaca ({e})")

    if total_eq and total_eq > 0:
        peak = max(state.get('peak_equity', total_eq), total_eq)
        state['peak_equity'] = peak
        dd = (total_eq - peak) / peak if peak > 0 else 0
        print(f"\n  Equity: {total_eq:.2f} | Peak: {peak:.2f} | DD: {dd:.2%}")

        if dd < -cfg['max_total_dd']:
            print(f"  🚨 KILL SWITCH DD {dd:.2%}")
            for sym in sorted(all_managed_symbols(client, state)):
                emergency_close(client, state, sym, dry_run)
            state['symbols'] = []
            state['picked'] = []
            state['halted'] = True
            state['halted_reason'] = 'max_dd'
            save_state(state)
            log_journal({'event': 'killswitch_dd', 'dd': dd})
            telegram_alert(f"🚨 KILL SWITCH DD {dd:.2%}", 'CRIT')
            return state
    else:
        # Jangan pernah pakai angka cadangan (mis. modal) — itu memicu kill switch palsu
        print("\n  ⚠ Equity tidak tersedia — cek drawdown dilewati step ini")

    # ═══ 3. RESCAN berdasarkan WAKTU (RESCAN_AFTER_BARS × durasi 1 bar) ═══
    now = time.time()
    rescan_sec = max(1, cfg['rescan_after_bars']) * granularity_to_seconds(cfg['granularity'])
    last_scan = state.get('last_scan_ts')
    need_scan = (last_scan is None) or (now - last_scan >= rescan_sec)

    if need_scan:
        print("\n  🔍 RESCAN universe...")
        picked, analyses = screen_universe(client)
        state['picked'] = picked
        state['analyses'] = {
            s: {k: v for k, v in a.items()
                if k in ('mode', 'arah_trade', 'label', 'harga', 'grid',
                         'HL', 'HH', 'mid', 'atr', 'skor')}
            for s, a in analyses.items()
        }
        state['last_scan_ts'] = now
        log_journal({'event': 'rescan', 'picked': picked})

        # Simbol yang masih punya grid / posisi / order TETAP dikelola
        # (sebelumnya daftar ditimpa picked → muncul ghost order).
        held = all_managed_symbols(client, state, positions=held_positions)
        extra = sorted(held - set(picked))
        if extra:
            print(f"  🔗 Tetap dikelola (masih ada grid/posisi/order): {extra}")
        state['symbols'] = list(dict.fromkeys(list(picked) + extra))

        if not state['symbols']:
            print("  ⚠ Tidak ada simbol eligible")
            save_state(state)
            return state

    symbols = list(state.get('symbols', []))
    picked_set = set(state.get('picked', symbols))
    print(f"\n  Trading {len(symbols)} symbols: {symbols}")

    # ═══ SCANNER ONLY MODE — log saja, tidak trade ═══
    if cfg.get('scanner_only_mode'):
        print(f"\n  🔍 SCANNER ONLY MODE — tidak place order")
        print(f"  {len(symbols)} token lolos filter:")
        for i, sym in enumerate(symbols, 1):
            a = state.get('analyses', {}).get(sym, {})
            mode = a.get('mode', '?')
            label = a.get('label', '?')
            skor = a.get('skor', 0)
            atr = a.get('atr', 0)
            harga = a.get('harga', 0)
            atr_pct = (atr / harga * 100) if harga > 0 else 0
            print(f"    {i:2d}. {sym:15s} mode={mode:6s} label={label:8s} "
                  f"skor={skor:5.1f} atr={atr_pct:5.2f}%")
        state['bar_count'] = state.get('bar_count', 0) + 1
        state['last_run'] = datetime.now().isoformat()
        save_state(state)
        return state

    # ═══ 4. PER SIMBOL: sync → analisis → trailing → grid ═══
    for symbol in symbols:
        sym_state = state.setdefault('sym_state', {}).setdefault(symbol, {})
        try:
            inst = client.get_instrument(symbol)
            if not inst:
                print(f"\n  ── {symbol} ── instrumen tidak ditemukan")
                continue

            print(f"\n  ── {symbol} ──")

            # 4a. SYNC FILLS dulu
            if sym_state.get('grid'):
                sym_state, cycles = sync_grid_fills(client, symbol, sym_state, cfg, inst, dry_run)
                if cycles > 0:
                    print(f"    ✅ {cycles} cycle(s) completed")

            # 4b. Candle & analisis
            candles = parse_candles(client.get_candles(symbol, limit=cfg['candle_limit']))
            if len(candles) < max(100, cfg['candle_limit'] // 2):
                print(f"    ⚠ candle kurang ({len(candles)})")
                continue
            analysis = analyze_token(candles)

            print(f"    mode={analysis['mode']} label={analysis['label']} "
                  f"adx={analysis['adx']:.1f} skor={analysis['skor']}")
            if analysis['HL'] and analysis['HH']:
                print(f"    range ${analysis['HL']:.6g} .. ${analysis['HH']:.6g} "
                      f"(mid ${analysis['mid']:.6g})")

            # 4c. TRAILING STOP (per sisi)
            sym_state = update_trailing_stop(client, symbol, analysis, sym_state, cfg, inst, dry_run)

            # Grid kosong (0 order, tanpa posisi/TP) tidak boleh memblokir simbol
            if sym_state.get('grid') and not grid_is_active(sym_state['grid']):
                print("    🧹 Grid kosong (0 order aktif) — dibersihkan")
                sym_state['grid'] = None
                sym_state['grid_mode'] = None

            # Simbol di luar hasil scan terbaru: hanya dikelola sampai selesai
            if symbol not in picked_set:
                g_old = sym_state.get('grid')
                if g_old and not grid_has_inventory(g_old) and not sym_state.get('has_position'):
                    # Tidak ada posisi/TP lagi → batalkan sisa entry pending (wind-down)
                    print("    ↘ di luar daftar scan & tanpa posisi — batalkan sisa entry pending")
                    if not dry_run:
                        client.cancel_all(symbol)
                    sym_state['grid'] = None
                    sym_state['grid_mode'] = None
                else:
                    print("    ↘ di luar daftar scan terbaru — tidak ada entry baru")
                continue

            # 4d. Grid baru / pasang ulang
            if not analysis['layak']:
                print(f"    ⏭  Tidak layak ({analysis['alasan_tren']})")
                continue

            if time.time() < sym_state.get('cooldown_until', 0):
                sisa = int(sym_state['cooldown_until'] - time.time())
                print(f"    ⏳ Cooldown setelah stop/emergency ({sisa}s lagi)")
                continue

            grid = sym_state.get('grid')
            new_mode = analysis['mode']

            if grid:
                if sym_state.get('grid_mode') == new_mode:
                    if dry_run:
                        print(f"    ⏭  Grid {new_mode} sudah aktif (dry-run)")
                    else:
                        replenish_grid(client, symbol, sym_state, analysis, cfg, inst, dry_run)
                        print(f"    ⏭  Grid {new_mode} aktif, sync terus")
                    continue

                if grid_has_inventory(grid) or sym_state.get('has_position'):
                    print(f"    ⏭  Mode {sym_state.get('grid_mode')}→{new_mode} tapi masih ada "
                          f"posisi/TP — grid lama dipertahankan sampai selesai")
                    continue

                print(f"    🔄 Mode {sym_state.get('grid_mode')}→{new_mode}, cancel grid lama")
                if not dry_run:
                    client.cancel_all(symbol)
                sym_state['grid'] = None

            try:
                client.set_margin_mode(symbol, cfg['margin_mode'])
            except Exception as e:
                print(f"    ⚠ set_margin_mode: {e}")
            try:
                client.set_leverage(symbol, cfg['leverage'])
            except Exception as e:
                print(f"    ⚠ set_leverage: {e}")

            grid, n = place_grid_orders(client, symbol, analysis, cfg, inst, dry_run)
            if n > 0:
                sym_state['grid'] = grid
                sym_state['grid_mode'] = new_mode
                sym_state['analysis_arah'] = analysis['arah']
                log_journal({'event': 'grid_placed', 'symbol': symbol,
                             'mode': new_mode, 'orders': n, 'skor': analysis['skor']})
            else:
                sym_state['grid'] = None
                sym_state['grid_mode'] = None
                print("    ⚠ 0 order terpasang — grid tidak disimpan, dicoba lagi step berikutnya")

        except Exception as e:
            print(f"  ❌ {symbol}: {e}")
            log_journal({'event': 'symbol_error', 'symbol': symbol, 'error': str(e)})
        finally:
            state['sym_state'][symbol] = sym_state

    # Bersihkan simbol yang sudah selesai & tidak lagi terpilih
    keep = []
    for s in state.get('symbols', []):
        ss = state['sym_state'].get(s, {})
        if s in picked_set or grid_is_active(ss.get('grid')) or ss.get('has_position'):
            keep.append(s)
        else:
            state['sym_state'].pop(s, None)
    state['symbols'] = keep

    # ═══ 5. SUMMARY ═══
    total_cycles = 0
    total_pnl = 0.0
    for sym, ss in state.get('sym_state', {}).items():
        g = ss.get('grid')
        if g:
            total_cycles += g.get('cycles_completed', 0)
            total_pnl += g.get('total_pnl', 0.0)

    state['total_cycles'] = total_cycles
    state['total_pnl'] = round(total_pnl, 4)
    state['bar_count'] = state.get('bar_count', 0) + 1
    state['last_run'] = datetime.now().isoformat()
    save_state(state)

    print(f"\n  Summary: {total_cycles} cycles | total PnL ${total_pnl:+.4f}")
    return state


# ═══════════════════════════════════════════════════════════════
# TEST CONNECTION
# ═══════════════════════════════════════════════════════════════
def test_connection(client, cfg):
    print("\n[TEST-CONNECTION]")
    print(f"  Mode: {cfg['mode']} | Demo header: {client.demo}")
    print(f"  Granularity: {cfg['granularity']} (interval={to_interval(cfg['granularity'])}) "
          f"| Candle limit: {cfg['candle_limit']}")
    print(f"  Leverage: {cfg['leverage']}x | Modal: {cfg['capital_usdt']} USDT")
    print(f"  Max symbols: {cfg['screener_max_symbols']}")
    print(f"  Trailing stop: {'ON' if cfg['trail_enabled'] else 'OFF'} "
          f"| SL exchange: {'ON' if cfg['exchange_sl'] else 'OFF'}")
    print(f"  ATR% filter: {cfg['min_atr_pct']:.2%} .. {cfg['max_atr_pct']:.2%}")

    ok = True

    try:
        bal = client.get_balance()
        print(f"\n  Equity: {bal}")
        if not bal.get('USDT'):
            print("  ⚠ equity USDT tidak terbaca dari /account/assets")
    except Exception as e:
        print(f"  ❌ balance: {e}")
        ok = False

    try:
        hm = client.hold_mode(force=True)
        print(f"  Hold mode: {hm or '(tidak terbaca)'}"
              f"{'' if client.is_hedge() else '  ⚠ ONE-WAY: mode netral tidak bisa jalan'}")
    except Exception as e:
        print(f"  ⚠ hold mode: {e}")

    try:
        insts = client.get_instruments()
        print(f"  Instruments: {len(insts)} pair")
        btc = next((i for i in insts if i.get('symbol') == 'BTCUSDT'), None)
        if btc:
            print(f"    BTCUSDT pricePrecision={btc.get('pricePrecision')} "
                  f"quantityPrecision={btc.get('quantityPrecision')} "
                  f"minOrderAmount={btc.get('minOrderAmount')} isRwa={btc.get('isRwa')}")
    except Exception as e:
        print(f"  ❌ instruments: {e}")
        ok = False

    try:
        tickers = client.get_tickers_all()
        print(f"  Tickers: {len(tickers)} pair")
        t = next((x for x in tickers if x.get('symbol') == 'BTCUSDT'), None)
        if t:
            print(f"    BTCUSDT last={t.get('lastPrice')} bid1={t.get('bid1Price')} "
                  f"ask1={t.get('ask1Price')} turnover24h={t.get('turnover24h')}")
    except Exception as e:
        print(f"  ❌ tickers: {e}")
        ok = False

    try:
        raw = client.get_candles('BTCUSDT', limit=100)
        print(f"  BTCUSDT candles: {len(raw)} bar")
        if len(raw) < 2:
            ok = False
    except Exception as e:
        print(f"  ❌ candles: {e}")
        ok = False

    try:
        hist = client.get_history_orders('BTCUSDT', limit=5)
        print(f"  History orders (BTCUSDT): {len(hist)} records")
        if hist:
            print(f"    Sample: orderId={str(hist[0].get('orderId', '?'))[:12]}... "
                  f"orderStatus={hist[0].get('orderStatus', '?')} "
                  f"cumExecQty={hist[0].get('cumExecQty', '?')}")
    except Exception as e:
        print(f"  ❌ history_orders: {e}")
        ok = False

    try:
        pos = client.get_positions()
        print(f"  Positions: {sum(1 for p in pos if pos_qty_of(p) > 0)} terbuka")
    except Exception as e:
        print(f"  ❌ positions: {e}")
        ok = False

    rt = (cfg['maker_bps'] + cfg['taker_bps'] + 2 * cfg['slippage_bps']) / 10_000
    min_atr = rt * 2 * 1.5
    print(f"\n  Fee roundtrip: {rt:.4%}")
    print(f"  Min ATR% for grid: {min_atr:.4%}")
    print(f"  Config MIN_ATR_PCT: {cfg['min_atr_pct']:.4%}")

    print(f"\n  {'✅ CONNECTION OK' if ok else '❌ ADA MASALAH'}")
    return ok


# ═══════════════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════════════
def main():
    p = argparse.ArgumentParser()
    p.add_argument('--test', action='store_true')
    p.add_argument('--scan', action='store_true')
    p.add_argument('--scan-full', action='store_true',
                   help='Scan semua token eligible (tanpa batas max_symbols)')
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

    explicit = 'live' if args.live else ('demo' if args.demo else None)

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

    # --reset tidak butuh kredensial
    if args.reset:
        kinds = [explicit] if explicit else list(STATE_KINDS)
        removed = []
        for k in kinds:
            f = Path(f'bot_state_{k}.json')
            if f.exists():
                f.unlink()
                removed.append(f.name)
        legacy = Path('bot_state.json')   # file state lama (dipakai bersama semua mode)
        if not explicit and legacy.exists():
            legacy.unlink()
            removed.append(legacy.name)
        print(f"🗑  state reset: {', '.join(removed) if removed else '(tidak ada file)'}")
        sys.exit(0)

    # Kredensial mengikuti mode yang dipilih (bukan hanya MODE di .env)
    CFG['api_key'], CFG['secret'], CFG['passphrase'] = credentials_for(CFG['mode'])
    if not (CFG['api_key'] and CFG['secret'] and CFG['passphrase']):
        print("❌ Kredensial tidak lengkap di .env")
        print("   Demo: BITGET_DEMO_KEY/SECRET/PASS")
        print("   Live: BITGET_API_KEY/SECRET_KEY/PASSPHRASE")
        sys.exit(1)

    client = BitgetClient(CFG)

    # State terpisah per mode. Perintah kontrol tanpa flag mengikuti MODE di .env.
    run_kind = 'dry' if dry_run else CFG['mode']
    control_kind = explicit or CFG['mode']

    if args.test:
        sys.exit(0 if test_connection(client, CFG) else 1)

    if args.scan:
        picked, _ = screen_universe(client)
        sys.exit(0 if picked else 1)

    if args.scan_full:
        picked, _ = scan_full_report(client)
        sys.exit(0)

    if args.status:
        use_state_file(control_kind)
        print(f"(state: {STATE_FILE.name})")
        st = load_state()
        print(json.dumps(st, indent=2, default=str))
        display_positions(client)
        sys.exit(0)

    if args.pause:
        use_state_file(control_kind)
        st = load_state()
        st['paused'] = True
        save_state(st)
        print(f"⏸  PAUSED ({STATE_FILE.name})")
        sys.exit(0)

    if args.resume:
        use_state_file(control_kind)
        st = load_state()
        st['paused'] = False
        st['halted'] = False
        st['halted_reason'] = None
        client.telemetry['consec_errors'] = 0
        save_state(st)
        print(f"▶️  RESUMED ({STATE_FILE.name})")
        sys.exit(0)

    use_state_file(run_kind)

    if args.close_all:
        st = load_state()
        syms = sorted(all_managed_symbols(client, st))
        print(f"  Menutup {len(syms)} simbol: {syms}")
        for sym in syms:
            emergency_close(client, st, sym, dry_run)
        st['symbols'] = []
        st['picked'] = []
        save_state(st)
        print("✅ all closed" if not dry_run else "✅ dry-run: tidak ada yang benar-benar ditutup")
        sys.exit(0)

    state = load_state()

    if args.once:
        run_step(client, state, CFG, dry_run)
        print("\n✅ Selesai (--once)")
    elif args.loop:
        print(f"\n🔁 Loop {CFG['poll_interval_sec']}s (Ctrl+C stop)")
        telegram_alert(f"Bot started, mode={'DRY' if dry_run else CFG['mode']}, "
                       f"symbols={CFG['screener_max_symbols']}", 'INFO')
        try:
            while True:
                try:
                    state = run_step(client, state, CFG, dry_run)
                except Exception as e:
                    print(f"  ❌ error: {e}")
                    log_journal({'event': 'loop_error', 'error': str(e)})
                time.sleep(CFG['poll_interval_sec'])
        except KeyboardInterrupt:
            print(f"\n⏹  stop. state di {STATE_FILE.name}")
            telegram_alert("Bot stopped by user", 'INFO')
    else:
        p.error('Pilih: --test / --scan / --once / --loop / --status / --pause / --resume / --close-all / --reset')


if __name__ == '__main__':
    main()
