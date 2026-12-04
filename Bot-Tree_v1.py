"""
============================================================
BOT SEMI-OTOMATIS — Bitget UTA v3 USDT-M Futures
============================================================
Single file, hanya butuh .env. Tidak import file lain.

Fitur:
  - Screener otomatis (volume, spread, ATR, ADX)
  - Regime classifier (RANGE/TREND/HIGH_VOL)
  - Hybrid grid + trend, transisi asimetris
  - Proteksi Grid: batas max_inventory_pct & auto-flatten saat range break
  - Fee-aware validation
  - Telemetri jaringan (latency_ms, stale feed > 60s) + exponential backoff & jitter
  - Circuit breaker saat exchange bermasalah (sinyal intervensi manual)
  - Deteksi partial fill besar & alert order reject ke journal
  - Audit trail alasan keputusan tiap bar (explainability)
  - Kill switch + manual override
  - State persistence, crash-safe + sinkronisasi posisi/order exchange saat restart
  - Cache instruments per siklus
  - CLI: --test, --scan, --once, --loop, --pause, --close-all, --status

Usage:
  python Bot-Tree_v1.py --test              # test koneksi + validasi
  python Bot-Tree_v1.py --scan              # scan universe, tampilkan ranking
  python Bot-Tree_v1.py --once --dry-run    # 1 siklus, tidak kirim order
  python Bot-Tree_v1.py --once --demo       # 1 siklus, kirim ke demo
  python Bot-Tree_v1.py --loop --demo       # loop, kirim ke demo
  python Bot-Tree_v1.py --status            # lihat state saat ini
  python Bot-Tree_v1.py --pause             # pause trading (state flag)
  python Bot-Tree_v1.py --resume            # resume
  python Bot-Tree_v1.py --close-all --demo  # flatten semua posisi sekarang
"""
import argparse
import base64
import hashlib
import hmac
import json
import os
import random
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import requests

# ═══════════════════════════════════════════════════════════════
# LOAD .env (tanpa dependency python-dotenv)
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


# ═══════════════════════════════════════════════════════════════
# CONFIG
# ═══════════════════════════════════════════════════════════════
MODE = _env('MODE', default='demo').lower()
if MODE not in ('demo', 'live'):
    raise SystemExit("MODE harus 'demo' atau 'live'")

CFG = {
    # ─── Mode & kredensial ───
    'mode': MODE,
    # Pilih kredensial berdasarkan MODE
      if MODE == 'live':
         _key  = _env('BITGET_API_KEY', 'BITGET_SECRET_KEY_PLACEHOLDER')
         _sec  = _env('BITGET_SECRET_KEY', 'BITGET_API_SECRET')
         _pass = _env('BITGET_PASSPHRASE')
      else:
         _key  = _env('BITGET_DEMO_KEY', 'BITGET_API_KEY')
         _sec  = _env('BITGET_DEMO_SECRET', 'BITGET_SECRET_KEY')
         _pass = _env('BITGET_DEMO_PASS', 'BITGET_PASSPHRASE')

      CFG['api_key']    = _key or ''
      CFG['secret']     = _sec or ''
      CFG['passphrase'] = _pass or ''

    'api_key': _env('BITGET_DEMO_KEY', 'BITGET_API_KEY', default=''),
    'secret': _env('BITGET_DEMO_SECRET', 'BITGET_SECRET_KEY', 'BITGET_API_SECRET', default=''),
    'passphrase': _env('BITGET_DEMO_PASS', 'BITGET_PASSPHRASE', default=''),
  
    'base_url': 'https://api.bitget.com',

    # ─── Modal & leverage ───
    'capital_usdt': float(_env('MODAL', 'CAPITAL', default='40')),
    'leverage': int(_env('LEVERAGE', default='3')),
    'margin_mode': _env('MARGIN_MODE', default='crossed'),

    # ─── Fee Bitget standard ───
    'maker_bps': float(_env('MAKER_BPS', default='2')),
    'taker_bps': float(_env('TAKER_BPS', default='6')),
    'slippage_bps': float(_env('SLIPPAGE_BPS', default='3')),

    # ─── Screener ───
    'min_vol24_usdt': float(_env('MIN_VOL24_USDT', default='50000000')),
    'max_spread_bps': float(_env('MAX_SPREAD_BPS', default='5')),
    'min_atr_pct': float(_env('MIN_ATR_PCT', default='0.5')),
    'max_atr_pct': float(_env('MAX_ATR_PCT', default='3.0')),
    'screener_max_symbols': int(_env('SCREENER_MAX_SYMBOLS', default='1')),
    'screener_blacklist': _env('SCREENER_BLACKLIST', default='').split(','),

    # ─── Regime ───
    'adx_trend': float(_env('ADX_TREND', default='25')),
    'adx_range': float(_env('ADX_RANGE', default='20')),
    'atr_pctile_high': float(_env('ATR_PCTILE_HIGH', default='0.85')),
    'atr_pctile_restore': float(_env('ATR_PCTILE_RESTORE', default='0.70')),
    'warmup_bars': int(_env('WARMUP_BARS', default='250')),

    # ─── Transition ───
    'confirmation_bars': int(_env('CONFIRM_BARS', default='3')),
    'cooldown_bars': int(_env('COOLDOWN_BARS', default='6')),

    # ─── Trend ───
    'ema_fast': int(_env('EMA_FAST', default='20')),
    'ema_slow': int(_env('EMA_SLOW', default='50')),
    'atr_stop_mult': float(_env('ATR_STOP_MULT', default='2.5')),
    'trail_atr_mult': float(_env('TRAIL_ATR_MULT', default='3.0')),
    'risk_per_trade': float(_env('RISK_PER_TRADE', default='0.008')),

    # ─── Grid & Range Protection ───
    'grid_levels': int(_env('GRID_LEVELS', default='5')),
    'grid_spacing': float(_env('GRID_SPACING', default='0.012')),
    'qty_per_grid_pct': float(_env('GRID_QTY_PCT', default='0.04')),
    'max_inventory_pct': float(_env('GRID_MAX_INV', default='0.40')),
    'range_lookback': int(_env('RANGE_LOOKBACK', default='200')),
    'range_buffer_pct': float(_env('RANGE_BUFFER', default='0.03')),
    'grid_break_buffer_pct': float(_env('GRID_BREAK_BUFFER', default='0.005')),
    'partial_fill_alert_pct': float(_env('PARTIAL_FILL_ALERT_PCT', default='0.25')),

    # ─── Kill switch & Circuit Breaker Outage ───
    'max_total_dd': float(_env('MAX_DD', default='0.20')),
    'outage_max_consec_errors': int(_env('OUTAGE_MAX_CONSEC_ERRORS', default='5')),
    'outage_cooldown_sec': float(_env('OUTAGE_COOLDOWN_SEC', default='120')),

    # ─── Market data, Telemetri & Audit ───
    'granularity': _env('GRANULARITY', default='15m'),
    'candle_limit': int(_env('CANDLE_LIMIT', default='300')),
    'feed_stale_sec': float(_env('FEED_STALE_SEC', default='60')),
    'latency_warn_ms': float(_env('LATENCY_WARN_MS', default='1000')),
    'http_max_retries': int(_env('HTTP_MAX_RETRIES', default='4')),
    'http_backoff_base_sec': float(_env('HTTP_BACKOFF_BASE_SEC', default='0.5')),
    'http_backoff_max_sec': float(_env('HTTP_BACKOFF_MAX_SEC', default='16.0')),
    'log_bar_decisions': _env('LOG_BAR_DECISIONS', default='true').lower() in ('1', 'true', 'yes'),

    # ─── Loop ───
    'poll_interval_sec': int(_env('POLL_INTERVAL', default='60')),
    'rescan_after_bars': int(_env('RESCAN_AFTER_BARS', default='8')),
}

STATE_FILE = Path('bot_state.json')
JOURNAL_FILE = Path('bot_journal.jsonl')


def granularity_to_seconds(granularity: str) -> int:
    """Konversi string timeframe Bitget (mis. '5m', '15m', '1h') ke detik."""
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
    line = json.dumps({'ts': datetime.now().isoformat(), **event}, default=str)
    with JOURNAL_FILE.open('a', encoding='utf-8') as f:
        f.write(line + '\n')
    print(f"  📓 {event.get('event')} {event.get('symbol', '')}")


# ═══════════════════════════════════════════════════════════════
# BITGET UTA v3 CLIENT (TELEMETRI + BACKOFF + CIRCUIT BREAKER)
# ═══════════════════════════════════════════════════════════════
class BitgetClient:
    def __init__(self, cfg):
        self.cfg = cfg
        self.demo = cfg['mode'] == 'demo'
        self.session = requests.Session()
        self.telemetry = {
            'total_requests': 0,
            'retry_count': 0,
            'slow_requests': 0,
            'last_latency_ms': 0.0,
            'max_latency_ms': 0.0,
            'avg_latency_ms': 0.0,
            'last_error': None,
            'consec_errors': 0,
            'circuit_open_until': 0.0,
            'manual_intervention_required': False,
        }

    def _sign(self, ts, method, path, query='', body=''):
        msg = ts + method.upper() + path + ('?' + query if query else '') + body
        mac = hmac.new(self.cfg['secret'].encode(), msg.encode(), hashlib.sha256)
        return base64.b64encode(mac.digest()).decode()

    def _sleep_backoff(self, attempt: int, reason: str, path: str):
        base = float(self.cfg.get('http_backoff_base_sec', 0.5))
        cap = float(self.cfg.get('http_backoff_max_sec', 16.0))
        exp_delay = min(cap, base * (2 ** attempt))
        jitter = random.uniform(0.0, max(0.1, exp_delay * 0.5))
        delay = min(cap, exp_delay + jitter)
        self.telemetry['retry_count'] += 1
        print(f"    ⏳ Retry {attempt + 1} ({path}) dalam {delay:.2f}s — {reason}")
        time.sleep(delay)

    def _record_latency(self, method: str, path: str, latency_ms: float):
        n = self.telemetry['total_requests']
        prev_avg = self.telemetry['avg_latency_ms']
        self.telemetry['last_latency_ms'] = round(latency_ms, 2)
        self.telemetry['max_latency_ms'] = round(max(self.telemetry['max_latency_ms'], latency_ms), 2)
        self.telemetry['avg_latency_ms'] = round(((prev_avg * (n - 1)) + latency_ms) / max(n, 1), 2)

        warn_ms = float(self.cfg.get('latency_warn_ms', 1000.0))
        if latency_ms > warn_ms:
            self.telemetry['slow_requests'] += 1
            print(f"    ⚠️ ALERT LATENCY: {method.upper()} {path} = {latency_ms:.0f}ms (> {warn_ms:.0f}ms)")
            log_journal({
                'event': 'alert_high_latency',
                'method': method.upper(),
                'path': path,
                'latency_ms': round(latency_ms, 2),
                'threshold_ms': warn_ms,
            })

    def _on_request_success(self):
        self.telemetry['consec_errors'] = 0

    def _on_request_failure(self, path: str, err_msg: str):
        self.telemetry['consec_errors'] += 1
        self.telemetry['last_error'] = err_msg
        threshold = int(self.cfg.get('outage_max_consec_errors', 5))
        if self.telemetry['consec_errors'] >= threshold:
            cooldown = float(self.cfg.get('outage_cooldown_sec', 120.0))
            self.telemetry['circuit_open_until'] = time.time() + cooldown
            self.telemetry['manual_intervention_required'] = True
            print(
                f"    🚨 CIRCUIT BREAKER OPEN ({path}): {self.telemetry['consec_errors']} error berturut-turut "
                f"— jeda {cooldown:.0f}s, PERIKSA MANUAL / EXCHANGE OUTAGE!"
            )
            log_journal({
                'event': 'alert_exchange_outage',
                'path': path,
                'consec_errors': self.telemetry['consec_errors'],
                'cooldown_sec': cooldown,
                'manual_intervention_required': True,
                'error': err_msg,
            })

    def is_circuit_open(self) -> tuple[bool, float]:
        rem = float(self.telemetry.get('circuit_open_until', 0.0)) - time.time()
        if rem > 0:
            return True, rem
        return False, 0.0

    def _request(self, method, path, params=None, body=None, retryable=True):
        is_open, rem_sec = self.is_circuit_open()
        if is_open:
            raise RuntimeError(f"Circuit breaker terbuka ({rem_sec:.1f}s tersisa) — indikasi exchange outage")

        query = '&'.join(f'{k}={v}' for k, v in (params or {}).items())
        body_str = json.dumps(body, separators=(',', ':')) if body else ''
        url = self.cfg['base_url'] + path + ('?' + query if query else '')
        max_retries = int(self.cfg.get('http_max_retries', 4)) if retryable else 0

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
                elif method.upper() == 'POST':
                    r = self.session.post(url, headers=headers, data=body_str, timeout=15)
                else:
                    raise ValueError(f'Method {method} tidak didukung')
            except requests.RequestException as e:
                latency_ms = (time.perf_counter() - t0) * 1000.0
                self._record_latency(method, path, latency_ms)
                last_exc = RuntimeError(f'Network error: {e}')
                if attempt < max_retries:
                    self._sleep_backoff(attempt, str(e), path)
                    continue
                self._on_request_failure(path, str(last_exc))
                raise last_exc

            latency_ms = (time.perf_counter() - t0) * 1000.0
            self._record_latency(method, path, latency_ms)

            if r.status_code in (429, 500, 502, 503, 504):
                last_exc = RuntimeError(f'HTTP {r.status_code}: {r.text[:150]}')
                if attempt < max_retries:
                    self._sleep_backoff(attempt, f'HTTP {r.status_code}', path)
                    continue
                self._on_request_failure(path, str(last_exc))
                raise last_exc

            try:
                data = r.json()
            except ValueError:
                err = RuntimeError(f'HTTP {r.status_code}: {r.text[:200]}')
                self._on_request_failure(path, str(err))
                raise err

            if r.status_code != 200:
                err = RuntimeError(f'HTTP {r.status_code}: {data.get("msg", r.text[:150])}')
                self._on_request_failure(path, str(err))
                raise err

            code = str(data.get('code', ''))
            if code != '00000':
                if code in ('40014', '429', '50000', '50001') and attempt < max_retries:
                    last_exc = RuntimeError(f'API {code}: {data.get("msg", "unknown")}')
                    self._sleep_backoff(attempt, f'API {code}', path)
                    continue
                err = RuntimeError(f'API {code}: {data.get("msg", "unknown")}')
                if code in ('40014', '429', '50000', '50001'):
                    self._on_request_failure(path, str(err))
                else:
                    # Respons terstruktur dari exchange (mis. order reject validasi) menandakan API hidup
                    self._on_request_success()
                raise err

            self._on_request_success()
            return data.get('data')

        if last_exc:
            self._on_request_failure(path, str(last_exc))
            raise last_exc
        return None

    # ─── Market ───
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

    # ─── Account ───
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

    def set_leverage(self, symbol, leverage):
        return self._request('POST', '/api/v3/account/set-leverage', body={
            'category': 'USDT-FUTURES', 'symbol': symbol,
            'leverage': str(leverage),
        })

    def set_margin_mode(self, symbol, mode='crossed'):
        return self._request('POST', '/api/v3/account/set-margin-mode', body={
            'category': 'USDT-FUTURES', 'symbol': symbol,
            'marginMode': mode,
        })

    # ─── Orders ───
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
                self._request('POST', '/api/v3/trade/cancel-order', body={
                    'category': 'USDT-FUTURES', 'symbol': symbol,
                    'orderId': o.get('orderId'),
                })

    def close_position(self, symbol, pos_side):
        """Market close semua posisi di posSide tertentu."""
        qty = 0.0
        for p in self.get_positions(symbol):
            if p.get('symbol') != symbol:
                continue
            hs = p.get('holdSide') or p.get('posSide')
            if hs != pos_side:
                continue
            qty = abs(float(p.get('total', 0) or p.get('available', 0) or 0))
            break
        if qty <= 0:
            return None
        side = 'sell' if pos_side == 'long' else 'buy'
        return self.place_order(symbol, side, pos_side, 'market', qty, reduce_only=True)


# ═══════════════════════════════════════════════════════════════
# FEED FRESHNESS CHECK (STALE > 60s)
# ═══════════════════════════════════════════════════════════════
def check_feed_freshness(symbol: str, last_candle_ms: float, ticker: dict | None, cfg: dict) -> tuple[bool, float, str]:
    """
    Cek apakah data market segar.
    Return: (is_fresh, age_sec, detail)
    """
    now_sec = time.time()
    stale_limit = float(cfg.get('feed_stale_sec', 60.0))

    if ticker:
        for k in ('ts', 'timestamp', 'uTime', 'cTime'):
            raw_ts = ticker.get(k)
            if raw_ts not in (None, ''):
                try:
                    t_sec = float(raw_ts) / 1000.0 if float(raw_ts) > 1e11 else float(raw_ts)
                    ticker_age = max(0.0, now_sec - t_sec)
                    if ticker_age > stale_limit:
                        return False, ticker_age, f'ticker stale {ticker_age:.1f}s > {stale_limit:.0f}s'
                    return True, ticker_age, f'ticker age {ticker_age:.1f}s'
                except (TypeError, ValueError):
                    pass

    candle_sec = float(last_candle_ms) / 1000.0
    bar_period = granularity_to_seconds(cfg.get('granularity', '15m'))
    candle_lag = max(0.0, (now_sec - candle_sec) - bar_period)
    if candle_lag > stale_limit:
        return False, candle_lag, f'candle lag {candle_lag:.1f}s > {stale_limit:.0f}s'
    return True, candle_lag, f'candle lag {candle_lag:.1f}s'


# ═══════════════════════════════════════════════════════════════
# INDICATORS
# ═══════════════════════════════════════════════════════════════
def _atr(df, period=14):
    tr = np.maximum(
        df['high'] - df['low'],
        np.maximum((df['high'] - df['close'].shift()).abs(),
                   (df['low'] - df['close'].shift()).abs()),
    )
    return tr.rolling(period).mean()


def _adx(df, period=14):
    up = df['high'].diff()
    down = -df['low'].diff()
    atr = _atr(df, period)
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0), index=df.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0), index=df.index)
    atr_safe = atr.replace(0, np.nan)
    plus_di = 100 * plus_dm.ewm(alpha=1/period).mean() / atr_safe
    minus_di = 100 * minus_dm.ewm(alpha=1/period).mean() / atr_safe
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.ewm(alpha=1/period).mean()


def enrich_indicators(df, cfg):
    df = df.copy()
    df['atr'] = _atr(df)
    df['adx'] = _adx(df)
    df['atr_pct'] = df['atr'].rolling(100).rank(pct=True)
    df['ema_fast'] = df['close'].ewm(span=cfg['ema_fast']).mean()
    df['ema_slow'] = df['close'].ewm(span=cfg['ema_slow']).mean()
    df['range_high'] = df['high'].rolling(cfg['range_lookback']).max()
    df['range_low'] = df['low'].rolling(cfg['range_lookback']).min()
    return df


def classify_regimes(df, cfg):
    """Hysteresis: RANGE↔TREND dengan ADX; HIGH_VOL override."""
    reg = ['RANGE'] * len(df)
    cur = 'RANGE'
    for i in range(1, len(df)):
        adx = df['adx'].iloc[i]
        atrp = df['atr_pct'].iloc[i]
        ef = df['ema_fast'].iloc[i]
        es = df['ema_slow'].iloc[i]
        if pd.isna(adx) or pd.isna(atrp):
            reg[i] = cur
            continue
        if cur != 'HIGH_VOL' and atrp > cfg['atr_pctile_high']:
            cur = 'HIGH_VOL'
        elif cur == 'HIGH_VOL':
            if atrp < cfg['atr_pctile_restore']:
                cur = 'RANGE'
        elif cur == 'RANGE':
            if adx > cfg['adx_trend']:
                cur = 'TREND_UP' if ef > es else 'TREND_DOWN'
        else:
            if adx < cfg['adx_range']:
                cur = 'RANGE'
            elif cur == 'TREND_UP' and ef < es:
                cur = 'TREND_DOWN'
            elif cur == 'TREND_DOWN' and ef > es:
                cur = 'TREND_UP'
        reg[i] = cur
    df['regime'] = reg
    return df


# ═══════════════════════════════════════════════════════════════
# FEE-AWARE
# ═══════════════════════════════════════════════════════════════
def roundtrip_cost_pct(cfg):
    """Total fee + slippage round-trip (persen)."""
    return (cfg['maker_bps'] + cfg['taker_bps'] + 2 * cfg['slippage_bps']) / 10_000


def min_grid_spacing(cfg, safety_mult=2.0):
    return roundtrip_cost_pct(cfg) * safety_mult


def validate_fee(cfg):
    rt = roundtrip_cost_pct(cfg)
    min_sp = min_grid_spacing(cfg)
    actual = cfg['grid_spacing']
    ok = actual >= min_sp
    print(f"  roundtrip cost = {rt:.4%}")
    print(f"  min spacing    = {min_sp:.4%} (2×)")
    print(f"  actual spacing = {actual:.4%}")
    print(f"  fee-aware      = {'✅ OK' if ok else '❌ terlalu rapat'}")
    return ok


# ═══════════════════════════════════════════════════════════════
# SCREENER — pilih token otomatis
# ═══════════════════════════════════════════════════════════════
def screen_symbol(client, symbol, cfg, inst_cache, strategy='auto'):
    r = {'symbol': symbol, 'eligible': False, 'score': 0, 'reason': ''}

    inst = inst_cache.get(symbol)
    if not inst:
        r['reason'] = 'no instrument'
        return r

    status = inst.get('status')
    if status and status not in ('normal', 'listed'):
        r['reason'] = f'status={status}'
        return r

    try:
        min_notional = float(inst.get('minTradeUSDT') or 5)
    except (TypeError, ValueError):
        min_notional = 5.0
    slot = cfg['capital_usdt'] * cfg['qty_per_grid_pct']
    if min_notional > slot * 0.9:
        r['reason'] = f'minNotional {min_notional} > slot {slot:.1f}'
        return r

    try:
        t = client.get_ticker(symbol)
    except Exception as e:
        r['reason'] = f'ticker: {e}'
        return r
    if not t:
        r['reason'] = 'no ticker'
        return r

    try:
        vol24 = float(t.get('usdtVolume') or t.get('quoteVolume') or 0)
    except (TypeError, ValueError):
        vol24 = 0
    r['vol24'] = vol24
    if vol24 < cfg['min_vol24_usdt']:
        r['reason'] = f'vol24 {vol24/1e6:.1f}M < {cfg["min_vol24_usdt"]/1e6:.0f}M'
        return r

    try:
        bid = float(t.get('bidPr') or t.get('bidPrice') or 0)
        ask = float(t.get('askPr') or t.get('askPrice') or 0)
        last = float(t.get('lastPr') or t.get('lastPrice') or 0)
    except (TypeError, ValueError):
        r['reason'] = 'bad price'
        return r
    if bid <= 0 or ask <= 0 or last <= 0:
        r['reason'] = 'bid/ask<=0'
        return r

    spread = (ask - bid) / last * 10_000
    r['spread'] = spread
    if spread > cfg['max_spread_bps']:
        r['reason'] = f'spread {spread:.1f}bps > {cfg["max_spread_bps"]}'
        return r

    try:
        raw = client.get_candles(symbol, limit=100)
    except Exception as e:
        r['reason'] = f'candles: {e}'
        return r
    if not raw or len(raw) < 60:
        r['reason'] = f'candles {len(raw)}'
        return r

    df = pd.DataFrame(raw, columns=['ts', 'open', 'high', 'low', 'close', 'bv', 'qv'])
    for c in ['open', 'high', 'low', 'close']:
        df[c] = df[c].astype(float)

    atr = _atr(df)
    atr_pct = (atr / df['close']).iloc[-1] * 100
    adx = _adx(df).iloc[-1]
    r['atr_pct'] = atr_pct
    r['adx'] = float(adx) if not pd.isna(adx) else 0

    if atr_pct < cfg['min_atr_pct']:
        r['reason'] = f'ATR {atr_pct:.2f}% < {cfg["min_atr_pct"]}%'
        return r
    if atr_pct > cfg['max_atr_pct']:
        r['reason'] = f'ATR {atr_pct:.2f}% > {cfg["max_atr_pct"]}%'
        return r

    if strategy == 'grid' and adx > 22:
        r['reason'] = f'ADX {adx:.1f}>22 (trending, no grid)'
        return r
    if strategy == 'trend' and adx < 25:
        r['reason'] = f'ADX {adx:.1f}<25 (tidak trending)'
        return r

    score = 0
    score += min(vol24 / 100_000_000, 3) * 10
    score += max(0, cfg['max_spread_bps'] - spread) * 2
    if strategy == 'grid':
        score += max(0, 22 - adx)
        score += max(0, 10 - abs(atr_pct - 1.5) * 5)
    elif strategy == 'trend':
        score += min(max(0, adx - 25), 15)
        score += min(atr_pct * 5, 15)
    else:
        score += 15

    r['score'] = score
    r['eligible'] = True
    r['reason'] = 'eligible'
    return r


def scan_universe(client, cfg, strategy='auto', max_symbols=1, inst_cache=None):
    print(f"\n[SCAN] strategy={strategy}, max={max_symbols}")
    if inst_cache is None:
        try:
            insts = client.get_instruments()
        except Exception as e:
            print(f"  ❌ instruments: {e}")
            return []
        inst_cache = {i.get('symbol'): i for i in insts if i.get('symbol')}

    blacklist = {s.strip() for s in cfg['screener_blacklist'] if s.strip()}
    candidates = [s for s in inst_cache if s.endswith('USDT') and s not in blacklist]
    print(f"  {len(candidates)} kandidat (USDT + tidak blacklist)")

    scored = []
    for sym in candidates:
        try:
            r = screen_symbol(client, sym, cfg, inst_cache, strategy)
            if r.get('eligible'):
                scored.append(r)
        except Exception:
            continue

    scored.sort(key=lambda x: x.get('score', 0), reverse=True)

    print(f"  {len(scored)} eligible")
    for s in scored[:min(10, len(scored))]:
        print(f"    ✅ {s['symbol']:15s} score={s['score']:6.1f} "
              f"vol={s['vol24']/1e6:6.1f}M spr={s['spread']:4.1f}bps "
              f"atr={s['atr_pct']:5.2f}% adx={s['adx']:5.1f}")

    picked = [s['symbol'] for s in scored[:max_symbols]]
    print(f"  PICKED: {picked}")
    return picked


# ═══════════════════════════════════════════════════════════════
# TRANSITION MANAGER
# ═══════════════════════════════════════════════════════════════
def _required_module(regime):
    if regime in ('TREND_UP', 'TREND_DOWN'):
        return 'TREND'
    if regime == 'RANGE':
        return 'GRID'
    return 'FLAT'


def update_transition(tm, bar_idx, regime, cfg):
    """
    tm: dict {active, pending_regime, pending_count, last_switch_bar}
    Return (tm_baru, action, module, detail_reason)
    """
    required = _required_module(regime)

    if regime != tm.get('pending_regime'):
        tm['pending_regime'] = regime
        tm['pending_count'] = 1
    else:
        tm['pending_count'] = tm.get('pending_count', 0) + 1

    active = tm.get('active', 'FLAT')

    if active != 'FLAT' and active != required:
        tm['active'] = 'FLAT'
        tm['last_switch_bar'] = bar_idx
        return tm, 'DEACTIVATE', active, f"regime_shifted_to_{regime}_requiring_{required}"

    if active == 'FLAT' and required != 'FLAT':
        need_conf = int(cfg['confirmation_bars'])
        if tm['pending_count'] < need_conf:
            return tm, 'HOLD', None, f"awaiting_confirmation_{tm['pending_count']}/{need_conf}_for_{required}"
        cd = int(cfg['cooldown_bars'])
        elapsed = bar_idx - tm.get('last_switch_bar', -999)
        if elapsed < cd:
            return tm, 'HOLD', None, f"cooldown_{elapsed}/{cd}_bars_before_{required}"
        tm['active'] = required
        tm['last_switch_bar'] = bar_idx
        return tm, 'ACTIVATE', required, f"confirmed_{need_conf}_bars_after_cooldown_for_{required}"

    return tm, 'HOLD', None, f"stay_active_{active}_regime_{regime}"


# ═══════════════════════════════════════════════════════════════
# GRID PLAN & PROTEKSI INVENTORY / RANGE BREAK
# ═══════════════════════════════════════════════════════════════
def build_grid_levels(center, rlo, rhi, cfg):
    sp = cfg['grid_spacing']
    n = cfg['grid_levels']
    lo = rlo * (1 - cfg['range_buffer_pct'])
    hi = rhi * (1 + cfg['range_buffer_pct'])
    buys, sells = [], []
    for i in range(1, n + 1):
        bp = center * (1 - sp) ** i
        spx = center * (1 + sp) ** i
        if bp >= lo:
            buys.append(bp)
        if spx <= hi:
            sells.append(spx)
    return sorted(buys, reverse=True), sorted(sells)


def grid_inventory_notional(grid: dict) -> tuple[float, float]:
    filled_notional = 0.0
    for tp in grid.get('tp_levels', []):
        filled_notional += float(tp.get('entry', 0.0)) * float(tp.get('qty', 0.0))

    if filled_notional <= 0:
        for lvl in grid.get('buy_levels', []):
            if lvl.get('filled'):
                filled_notional += float(lvl.get('price', 0.0)) * float(lvl.get('qty', 0.0))

    pending_notional = 0.0
    for lvl in grid.get('buy_levels', []):
        if lvl.get('order_id') and not lvl.get('filled'):
            pending_notional += float(lvl.get('price', 0.0)) * float(lvl.get('qty', 0.0))

    return filled_notional, pending_notional


def check_grid_range_break(client, symbol, sym_state, latest_row, bar_idx, cfg, inst, dry_run) -> bool:
    grid = sym_state.get('grid')
    tm = sym_state.get('tm') or {}
    if tm.get('active') != 'GRID' or not grid:
        return False

    bounds = grid.get('bounds') or {}
    rlo = float(bounds.get('range_low') or latest_row.get('range_low') or 0.0)
    rhi = float(bounds.get('range_high') or latest_row.get('range_high') or 0.0)
    if rlo <= 0 or rhi <= 0:
        return False

    buf = float(cfg.get('range_buffer_pct', 0.03)) + float(cfg.get('grid_break_buffer_pct', 0.005))
    lower_break = rlo * (1.0 - buf)
    upper_break = rhi * (1.0 + buf)

    close_px = float(latest_row['close'])
    low_px = float(latest_row['low'])
    high_px = float(latest_row['high'])

    break_reason = None
    if close_px < lower_break or low_px < lower_break:
        break_reason = f'downside_break (px={min(close_px, low_px):.2f} < {lower_break:.2f})'
    elif close_px > upper_break or high_px > upper_break:
        break_reason = f'upside_break (px={max(close_px, high_px):.2f} > {upper_break:.2f})'

    if not break_reason:
        return False

    print(f"    🚨 GRID RANGE-BREAK FLATTEN: {break_reason}")
    exec_action(client, symbol, 'cancel_all', {}, inst, dry_run)
    exec_action(client, symbol, 'close_trend', {'side': 'long'}, inst, dry_run)

    tm['active'] = 'FLAT'
    tm['last_switch_bar'] = bar_idx
    sym_state['tm'] = tm
    sym_state['grid'] = None
    sym_state['trend'] = None

    log_journal({
        'event': 'grid_range_break_flatten',
        'symbol': symbol,
        'reason': break_reason,
        'lower_break': lower_break,
        'upper_break': upper_break,
    })
    return True


# ═══════════════════════════════════════════════════════════════
# PRECISION & CACHE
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


def get_instruments_cached(client, cycle_cache=None, force=False):
    if cycle_cache is not None and not force and 'inst_cache' in cycle_cache:
        return cycle_cache['inst_cache']
    insts = client.get_instruments()
    inst_cache = {i.get('symbol'): i for i in insts if i.get('symbol')}
    if cycle_cache is not None:
        cycle_cache['inst_cache'] = inst_cache
    return inst_cache


# ═══════════════════════════════════════════════════════════════
# STATE & EXCHANGE RECONCILIATION
# ═══════════════════════════════════════════════════════════════
def load_state():
    if STATE_FILE.exists():
        try:
            st = json.loads(STATE_FILE.read_text(encoding='utf-8'))
            if isinstance(st, dict):
                st['_needs_exchange_sync'] = True
                return st
        except Exception:
            pass
    return {'_needs_exchange_sync': True}


def save_state(state):
    to_save = {k: v for k, v in state.items() if not str(k).startswith('_')}
    STATE_FILE.write_text(json.dumps(to_save, indent=2, default=str), encoding='utf-8')


def _pos_qty(pos):
    for key in ('total', 'available', 'size', 'holdVol'):
        val = pos.get(key)
        if val is not None and val != '':
            try:
                q = abs(float(val))
                if q > 0:
                    return q
            except (TypeError, ValueError):
                continue
    return 0.0


def _pos_side(pos):
    raw = str(pos.get('holdSide') or pos.get('posSide') or '').lower()
    if raw in ('long', 'short'):
        return raw
    try:
        amt = float(pos.get('total') or pos.get('size') or 0)
        return 'long' if amt >= 0 else 'short'
    except (TypeError, ValueError):
        return 'long'


def sync_from_exchange(client, state, cfg, inst_cache=None):
    print("  🔄 SYNC state dari exchange (positions & open orders)...")
    positions = client.get_positions()
    open_orders = client.get_open_orders()

    pos_by_sym = {}
    for p in positions:
        sym = p.get('symbol')
        qty = _pos_qty(p)
        if not sym or qty <= 0:
            continue
        side = _pos_side(p)
        entry = 0.0
        for ek in ('openAvgPrice', 'avgOpenPrice', 'averageOpenPrice', 'openPriceAvg', 'entryPrice'):
            if p.get(ek) not in (None, ''):
                try:
                    entry = float(p[ek])
                    break
                except (TypeError, ValueError):
                    pass
        pos_by_sym.setdefault(sym, []).append({
            'side': side,
            'qty': qty,
            'entry': entry,
        })

    orders_by_sym = {}
    for o in open_orders:
        sym = o.get('symbol')
        if not sym:
            continue
        orders_by_sym.setdefault(sym, []).append(o)

    sym_states = state.setdefault('sym_state', {})
    active_syms = list(state.get('symbols') or [])

    for sym in set(pos_by_sym.keys()) | set(orders_by_sym.keys()):
        if sym not in active_syms:
            active_syms.append(sym)
        sym_states.setdefault(sym, {})

    all_known_syms = set(sym_states.keys()) | set(pos_by_sym.keys()) | set(orders_by_sym.keys())

    for sym in sorted(all_known_syms):
        ss = sym_states.setdefault(sym, {})
        s_pos = pos_by_sym.get(sym, [])
        s_ord = orders_by_sym.get(sym, [])
        tm = ss.setdefault('tm', {
            'active': 'FLAT',
            'pending_regime': None,
            'pending_count': 0,
            'last_switch_bar': -999,
        })

        buy_orders = []
        tp_orders = []
        for o in s_ord:
            side = str(o.get('side') or '').lower()
            ro = str(o.get('reduceOnly') or '').lower() in ('yes', 'true', '1')
            px = 0.0
            try:
                px = float(o.get('price') or 0)
            except (TypeError, ValueError):
                pass
            qty = 0.0
            try:
                qty = float(o.get('qty') or o.get('size') or 0)
            except (TypeError, ValueError):
                pass
            item = {
                'order_id': o.get('orderId'),
                'price': px,
                'qty': qty,
                'side': side,
                'reduce_only': ro,
            }
            if side == 'buy' and not ro:
                buy_orders.append(item)
            elif side == 'sell' and ro:
                tp_orders.append(item)

        if buy_orders or tp_orders:
            tm['active'] = 'GRID'
            grid = ss.get('grid') or {'buy_levels': [], 'sell_levels': [], 'tp_levels': []}
            existing_by_oid = {
                lvl.get('order_id'): lvl
                for lvl in grid.get('buy_levels', [])
                if lvl.get('order_id')
            }
            rebuilt_buys = []
            for bo in buy_orders:
                oid = bo['order_id']
                prev_lvl = existing_by_oid.get(oid)
                rebuilt_buys.append({
                    'price': bo['price'] or (prev_lvl['price'] if prev_lvl else 0.0),
                    'qty': bo['qty'] or (prev_lvl['qty'] if prev_lvl else 0.0),
                    'order_id': oid,
                    'filled': False,
                })

            long_pos = next((p for p in s_pos if p['side'] == 'long'), None)
            rebuilt_tps = []
            sp = cfg['grid_spacing']
            for tpo in tp_orders:
                entry_est = tpo['price'] / (1 + sp) if (1 + sp) > 0 else tpo['price']
                rebuilt_tps.append({
                    'entry': entry_est,
                    'price': tpo['price'],
                    'qty': tpo['qty'],
                    'order_id': tpo['order_id'],
                })

            if long_pos and not rebuilt_tps and not rebuilt_buys:
                tp_px = long_pos['entry'] * (1 + sp) if long_pos['entry'] > 0 else 0.0
                if tp_px > 0:
                    rebuilt_tps.append({
                        'entry': long_pos['entry'],
                        'price': tp_px,
                        'qty': long_pos['qty'],
                        'order_id': None,
                    })

            grid['buy_levels'] = rebuilt_buys
            grid['tp_levels'] = rebuilt_tps
            ss['grid'] = grid
            ss['trend'] = None
        elif s_pos:
            primary = s_pos[0]
            tm['active'] = 'TREND'
            prev_trend = ss.get('trend') or {}
            ss['trend'] = {
                'side': primary['side'],
                'entry': primary['entry'] if primary['entry'] > 0 else prev_trend.get('entry', 0.0),
                'qty': primary['qty'],
                'stop': prev_trend.get('stop', 0.0),
                'bar': prev_trend.get('bar', 0),
                'synced_from_exchange': True,
            }
            ss['grid'] = None
        else:
            if tm.get('active') != 'FLAT' or ss.get('trend') or ss.get('grid'):
                tm['active'] = 'FLAT'
            ss['trend'] = None
            ss['grid'] = None

        print(f"    • {sym}: pos={len(s_pos)}, open_orders={len(s_ord)}, module={tm['active']}")

    state['symbols'] = active_syms
    state['_needs_exchange_sync'] = False
    log_journal({
        'event': 'exchange_sync',
        'positions_count': len(positions),
        'open_orders_count': len(open_orders),
        'symbols': active_syms,
    })
    return state


# ═══════════════════════════════════════════════════════════════
# ORDER EXECUTION (+ ALERT ORDER REJECT)
# ═══════════════════════════════════════════════════════════════
def _reject_alert(symbol: str, action: str, payload: dict, err: Exception):
    msg = str(err)
    print(f"    🚨 ORDER REJECT ({symbol} | {action}): {msg}")
    log_journal({
        'event': 'alert_order_reject',
        'symbol': symbol,
        'action': action,
        'payload': payload,
        'error': msg,
    })


def exec_action(client, symbol, action, payload, inst, dry_run):
    qty_prec, price_prec = get_precision(inst)

    if action == 'open_trend':
        side = payload['side']
        qty = rnd(payload['qty'], qty_prec)
        order_side = 'buy' if side == 'long' else 'sell'
        print(f"    → TREND {side} qty={qty} stop={payload['stop']:.2f}")
        if dry_run:
            return {'dry_run': True}
        try:
            return client.place_order(symbol, order_side, side, 'market', qty)
        except Exception as e:
            _reject_alert(symbol, action, {'side': side, 'qty': qty, 'stop': payload.get('stop')}, e)
            return None

    if action == 'close_trend':
        side = payload['side']
        print(f"    → CLOSE {side}")
        if dry_run:
            return {'dry_run': True}
        try:
            return client.close_position(symbol, side)
        except Exception as e:
            _reject_alert(symbol, action, {'side': side}, e)
            return None

    if action == 'cancel_all':
        print("    → CANCEL ALL")
        if dry_run:
            return True
        try:
            client.cancel_all(symbol)
            return True
        except Exception as e:
            _reject_alert(symbol, action, {}, e)
            return None

    if action == 'cancel_order':
        oid = payload.get('order_id')
        print(f"    → CANCEL ORDER {oid}")
        if dry_run or not oid:
            return True
        try:
            client._request('POST', '/api/v3/trade/cancel-order', body={
                'category': 'USDT-FUTURES',
                'symbol': symbol,
                'orderId': oid,
            })
            return True
        except Exception as e:
            _reject_alert(symbol, action, {'order_id': oid}, e)
            return None

    if action == 'grid_buy':
        px = rnd(payload['price'], price_prec)
        qty = rnd(payload['qty'], qty_prec)
        print(f"    → GRID BUY @ {px} qty={qty}")
        if dry_run:
            return {'dry_run': True}
        try:
            return client.place_order(symbol, 'buy', 'long', 'limit', qty,
                                      price=px, tif='post_only')
        except Exception as e:
            _reject_alert(symbol, action, {'price': px, 'qty': qty}, e)
            return None

    if action == 'grid_sell':
        px = rnd(payload['price'], price_prec)
        qty = rnd(payload['qty'], qty_prec)
        print(f"    → GRID SELL @ {px} qty={qty}")
        if dry_run:
            return {'dry_run': True}
        try:
            return client.place_order(symbol, 'sell', 'long', 'limit', qty,
                                      price=px, tif='post_only',
                                      reduce_only=True)
        except Exception as e:
            _reject_alert(symbol, action, {'price': px, 'qty': qty}, e)
            return None

    return None


# ═══════════════════════════════════════════════════════════════
# GRID LIFECYCLE (INVENTORY-CAPPED + PARTIAL FILL ALERT)
# ═══════════════════════════════════════════════════════════════
def _detect_partial_fills(symbol: str, orders: list[dict], cfg: dict):
    """Deteksi order terbuka yang sudah terisi sebagian secara signifikan."""
    thresh = float(cfg.get('partial_fill_alert_pct', 0.25))
    for o in orders:
        oid = o.get('orderId')
        try:
            orig_qty = float(o.get('qty') or o.get('size') or 0.0)
        except (TypeError, ValueError):
            orig_qty = 0.0
        if orig_qty <= 0:
            continue

        filled_qty = None
        for fk in ('filledQty', 'accFillSz', 'fillSz', 'tradedSize', 'executedQty'):
            if o.get(fk) not in (None, ''):
                try:
                    filled_qty = float(o[fk])
                    break
                except (TypeError, ValueError):
                    pass

        if filled_qty is None:
            for lk in ('leavesQty', 'unfilledQty', 'remQty'):
                if o.get(lk) not in (None, ''):
                    try:
                        leaves = float(o[lk])
                        filled_qty = max(0.0, orig_qty - leaves)
                        break
                    except (TypeError, ValueError):
                        pass

        if filled_qty is not None and 0.0 < filled_qty < orig_qty:
            fill_ratio = filled_qty / orig_qty
            if fill_ratio >= thresh:
                print(
                    f"    ⚠️ ALERT PARTIAL FILL BESAR ({symbol} | oid={oid}): "
                    f"{filled_qty:.6f}/{orig_qty:.6f} ({fill_ratio:.1%})"
                )
                log_journal({
                    'event': 'alert_partial_fill',
                    'symbol': symbol,
                    'order_id': oid,
                    'side': o.get('side'),
                    'filled_qty': filled_qty,
                    'orig_qty': orig_qty,
                    'fill_ratio': round(fill_ratio, 4),
                    'threshold': thresh,
                })


def grid_place_initial(client, symbol, state, cfg, inst, dry_run):
    grid = state.get('grid') or {}
    equity = float(state.get('equity', cfg['capital_usdt']))
    lev = float(cfg.get('leverage', 1))
    max_inv_notional = equity * lev * float(cfg['max_inventory_pct'])
    slot = equity * float(cfg['qty_per_grid_pct'])

    filled_notional, pending_notional = grid_inventory_notional(grid)
    committed = filled_notional + pending_notional

    for lvl in grid.get('buy_levels', []):
        if lvl.get('order_id') or lvl.get('filled'):
            continue
        if committed + slot > max_inv_notional + 1e-9:
            print(f"    🛡 GRID MAX INVENTORY CAP ({committed:.2f}/{max_inv_notional:.2f} USDT) — skip level @ {lvl['price']:.2f}")
            break
        px = float(lvl['price'])
        qty = slot / px
        r = exec_action(client, symbol, 'grid_buy',
                        {'price': px, 'qty': qty}, inst, dry_run)
        if r is not None:
            lvl['order_id'] = r.get('orderId') if isinstance(r, dict) else None
            lvl['qty'] = qty
            committed += slot

    state['grid'] = grid
    return state


def grid_sync_fills(client, symbol, state, cfg, inst, dry_run):
    grid = state.get('grid') or {}
    if not grid:
        return state
    try:
        opens = client.get_open_orders(symbol)
    except Exception:
        return state

    _detect_partial_fills(symbol, opens, cfg)

    open_ids = {o.get('orderId') for o in opens if o.get('orderId')}
    sp = float(cfg['grid_spacing'])

    equity = float(state.get('equity', cfg['capital_usdt']))
    lev = float(cfg.get('leverage', 1))
    max_inv_notional = equity * lev * float(cfg['max_inventory_pct'])

    for lvl in grid.get('buy_levels', []):
        oid = lvl.get('order_id')
        if not oid or lvl.get('filled'):
            continue
        if oid not in open_ids:
            filled_notional, _ = grid_inventory_notional(grid)
            fill_val = float(lvl['price']) * float(lvl.get('qty', 0.0))
            if filled_notional + fill_val > max_inv_notional + 1e-9:
                print(f"    ⚠️ ALERT GRID INVENTORY CAP TERLAMPAUI ({filled_notional + fill_val:.2f} > {max_inv_notional:.2f} USDT)")
                log_journal({
                    'event': 'alert_grid_inventory_cap',
                    'symbol': symbol,
                    'filled_notional': filled_notional + fill_val,
                    'max_inv_notional': max_inv_notional,
                })

            print(f"    🟢 BUY filled @ {lvl['price']:.2f} → place TP")
            lvl['filled'] = True
            tp_px = lvl['price'] * (1 + sp)
            qty = lvl.get('qty', 0)
            r = exec_action(client, symbol, 'grid_sell',
                            {'price': tp_px, 'qty': qty}, inst, dry_run)
            if r is not None:
                grid.setdefault('tp_levels', []).append({
                    'entry': lvl['price'], 'price': tp_px, 'qty': qty,
                    'order_id': r.get('orderId') if isinstance(r, dict) else None,
                })
                log_journal({'event': 'grid_buy_filled', 'symbol': symbol,
                             'entry': lvl['price'], 'tp': tp_px, 'qty': qty})

    filled_now, pending_now = grid_inventory_notional(grid)
    if filled_now >= max_inv_notional - 1e-9 and pending_now > 0:
        for lvl in grid.get('buy_levels', []):
            oid = lvl.get('order_id')
            if oid and not lvl.get('filled'):
                print(f"    🛡 Batalkan pending GRID BUY @ {lvl['price']:.2f} (max inventory tercapai)")
                exec_action(client, symbol, 'cancel_order', {'order_id': oid}, inst, dry_run)
                lvl['order_id'] = None

    remaining = []
    for tp in grid.get('tp_levels', []):
        oid = tp.get('order_id')
        if oid and oid in open_ids:
            remaining.append(tp)
            continue
        if oid is None and not dry_run:
            r = exec_action(client, symbol, 'grid_sell',
                            {'price': tp['price'], 'qty': tp['qty']}, inst, dry_run)
            if r is not None:
                tp['order_id'] = r.get('orderId') if isinstance(r, dict) else None
                remaining.append(tp)
            continue
        pnl = (tp['price'] - tp['entry']) * tp['qty']
        print(f"    🔵 TP filled @ {tp['price']:.2f} pnl=${pnl:.2f}")
        log_journal({'event': 'grid_cycle_complete', 'symbol': symbol,
                     'entry': tp['entry'], 'exit': tp['price'],
                     'qty': tp['qty'], 'pnl': pnl})
        for lvl in grid.get('buy_levels', []):
            if abs(lvl['price'] - tp['entry']) < 1e-6:
                lvl['filled'] = False
                lvl['order_id'] = None
                break
    grid['tp_levels'] = remaining
    state['grid'] = grid
    return state


# ═══════════════════════════════════════════════════════════════
# MAIN STEP — 1 siklus
# ═══════════════════════════════════════════════════════════════
def run_step(client, state, cfg, dry_run):
    print(f"\n{'═' * 60}")
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] STEP")

    if state.get('paused'):
        print("  ⏸  PAUSED — skip")
        return state

    is_open, rem_sec = client.is_circuit_open()
    if is_open:
        print(
            f"  🚨 CIRCUIT BREAKER AKTIF ({rem_sec:.1f}s tersisa) — skip siklus, "
            f"cek koneksi/exchange manual (consec_errors={client.telemetry['consec_errors']})"
        )
        state['telemetry'] = dict(client.telemetry)
        save_state(state)
        return state

    cycle_cache = {}
    try:
        inst_cache = get_instruments_cached(client, cycle_cache)
    except Exception as e:
        print(f"  ⚠ gagal cache instruments: {e}")
        inst_cache = {}

    if state.get('_needs_exchange_sync'):
        try:
            state = sync_from_exchange(client, state, cfg, inst_cache)
        except Exception as e:
            print(f"  ⚠ sync exchange gagal: {e}")

    bar_count = state.get('bar_count', 0)
    need_scan = (
        not state.get('symbols')
        or bar_count >= cfg['rescan_after_bars']
    )

    if need_scan:
        print("  🔍 RESCAN universe")
        picked = scan_universe(client, cfg, strategy='auto',
                               max_symbols=cfg['screener_max_symbols'],
                               inst_cache=inst_cache)
        state['symbols'] = picked
        state['bar_count'] = 0
        log_journal({'event': 'rescan', 'picked': picked})
        if not picked:
            print("  ⚠ Tidak ada simbol eligible, tunggu siklus berikut")
            state['telemetry'] = dict(client.telemetry)
            save_state(state)
            return state

    symbols = state.get('symbols', [])

    try:
        bal = client.get_balance()
    except Exception:
        bal = {}
    total_eq = bal.get('USDT', cfg['capital_usdt'])
    per_sym = total_eq / max(len(symbols), 1)
    print(f"  Equity total: {total_eq:.2f}, per simbol: {per_sym:.2f}")

    peak = max(state.get('peak_equity', total_eq), total_eq)
    state['peak_equity'] = peak
    dd = (total_eq - peak) / peak if peak > 0 else 0
    if dd < -cfg['max_total_dd']:
        print(f"  🚨 KILL SWITCH portfolio DD {dd:.2%}")
        for sym in symbols:
            inst = inst_cache.get(sym)
            exec_action(client, sym, 'cancel_all', {}, inst, dry_run)
            for side in ('long', 'short'):
                exec_action(client, sym, 'close_trend', {'side': side}, inst, dry_run)
        state['symbols'] = []
        state['halted'] = True
        state['telemetry'] = dict(client.telemetry)
        log_journal({'event': 'killswitch', 'dd': dd})
        save_state(state)
        return state

    if state.get('halted'):
        print("  ⏸  HALTED — jalankan --resume untuk clear")
        state['telemetry'] = dict(client.telemetry)
        save_state(state)
        return state

    for symbol in symbols:
        try:
            sym_state = state.setdefault('sym_state', {}).setdefault(symbol, {})
            sym_state['equity'] = per_sym
            sym_state = _trade_symbol(client, symbol, sym_state, cfg, dry_run, inst_cache)
            state['sym_state'][symbol] = sym_state
        except Exception as e:
            print(f"  ❌ {symbol}: {e}")

    state['bar_count'] = bar_count + 1
    state['last_run'] = datetime.now().isoformat()
    state['telemetry'] = dict(client.telemetry)
    save_state(state)
    return state


def _record_decision(symbol: str, sym_state: dict, latest: pd.Series, cfg: dict,
                     decision_code: str, reason: str, extra: dict | None = None):
    """Simpan dan opsional tulis ke jurnal alasan keputusan tiap bar."""
    record = {
        'bar_ts': str(latest.get('ts', '')),
        'symbol': symbol,
        'regime': str(latest.get('regime', '')),
        'active_module': (sym_state.get('tm') or {}).get('active', 'FLAT'),
        'decision': decision_code,
        'reason': reason,
        'close': round(float(latest['close']), 6) if pd.notna(latest.get('close')) else None,
        'adx': round(float(latest['adx']), 2) if pd.notna(latest.get('adx')) else None,
        'atr_pct': round(float(latest['atr_pct']), 4) if pd.notna(latest.get('atr_pct')) else None,
        'ema_fast': round(float(latest['ema_fast']), 6) if pd.notna(latest.get('ema_fast')) else None,
        'ema_slow': round(float(latest['ema_slow']), 6) if pd.notna(latest.get('ema_slow')) else None,
    }
    if extra:
        record.update(extra)
    sym_state['last_decision'] = record
    if cfg.get('log_bar_decisions', True):
        with JOURNAL_FILE.open('a', encoding='utf-8') as f:
            f.write(json.dumps({'ts': datetime.now().isoformat(), 'event': 'bar_decision', **record}, default=str) + '\n')


def _trade_symbol(client, symbol, sym_state, cfg, dry_run, inst_cache=None):
    """Trade 1 simbol: fetch → freshness → regime → range-break → transition → action."""
    print(f"\n  ── {symbol} ──")
    inst = (inst_cache or {}).get(symbol)

    try:
        raw = client.get_candles(symbol)
    except Exception as e:
        print(f"    ❌ candles: {e}")
        return sym_state
    if not raw or len(raw) < cfg['warmup_bars']:
        print(f"    ⚠ data kurang {len(raw)}")
        return sym_state

    ticker = None
    try:
        ticker = client.get_ticker(symbol)
    except Exception:
        ticker = None

    last_candle_ms = float(raw[-1][0])
    is_fresh, feed_age_sec, feed_detail = check_feed_freshness(symbol, last_candle_ms, ticker, cfg)
    sym_state['feed_age_sec'] = round(feed_age_sec, 2)
    sym_state['last_feed_check'] = datetime.now().isoformat()
    if not is_fresh:
        print(f"    ⚠️ ALERT STALE FEED ({symbol}): {feed_detail} — skip eksekusi baru")
        log_journal({
            'event': 'alert_stale_feed',
            'symbol': symbol,
            'age_sec': round(feed_age_sec, 2),
            'detail': feed_detail,
        })
        return sym_state

    df = pd.DataFrame(raw, columns=['ts', 'open', 'high', 'low', 'close', 'bv', 'qv'])
    for c in ['open', 'high', 'low', 'close']:
        df[c] = df[c].astype(float)
    df['ts'] = pd.to_datetime(df['ts'].astype('int64'), unit='ms')

    df = enrich_indicators(df, cfg)
    df = classify_regimes(df, cfg)
    latest = df.iloc[-1]
    regime = latest['regime']
    bar_idx = len(df) - 1
    equity = sym_state.get('equity', cfg['capital_usdt'])

    if check_grid_range_break(client, symbol, sym_state, latest, bar_idx, cfg, inst, dry_run):
        _record_decision(
            symbol, sym_state, latest, cfg,
            'FLATTEN_RANGE_BREAK',
            f"harga menembus batas range grid (rlo={latest['range_low']}, rhi={latest['range_high']})",
        )
        return sym_state

    last_ts = sym_state.get('last_ts')
    cur_ts = str(df['ts'].iloc[-1])
    if last_ts == cur_ts:
        print(f"    ⏭ bar {cur_ts} sudah diproses ({feed_detail})")
        if sym_state.get('tm', {}).get('active') == 'GRID':
            sym_state = grid_sync_fills(client, symbol, sym_state, cfg, inst, dry_run)
        return sym_state

    print(f"    close={latest['close']:.2f} regime={regime} "
          f"adx={latest['adx']:.1f} atr%={latest['atr_pct']:.2f} eq={equity:.2f} ({feed_detail})")

    tm = sym_state.get('tm') or {'active': 'FLAT', 'pending_regime': None,
                                 'pending_count': 0, 'last_switch_bar': -999}
    tm, action, module, trans_reason = update_transition(tm, bar_idx, regime, cfg)
    sym_state['tm'] = tm
    print(f"    transition: {action} {module or ''} ({trans_reason})")

    decision_code = f"{action}_{module or tm.get('active', 'FLAT')}"
    decision_reason = trans_reason

    # ─── DEACTIVATE ───
    if action == 'DEACTIVATE':
        print(f"    ⛔ DEACTIVATE {module}")
        exec_action(client, symbol, 'cancel_all', {}, inst, dry_run)
        for side in ('long', 'short'):
            exec_action(client, symbol, 'close_trend', {'side': side}, inst, dry_run)
        sym_state['trend'] = None
        sym_state['grid'] = None
        log_journal({'event': 'deactivate', 'symbol': symbol,
                     'from': module, 'regime': regime, 'reason': trans_reason})

    # ─── ACTIVATE ───
    elif action == 'ACTIVATE':
        if module == 'TREND':
            row, prev = df.iloc[-1], df.iloc[-2]
            stop_dist = cfg['atr_stop_mult'] * row['atr']
            side = None
            if regime == 'TREND_UP' and row['ema_fast'] > row['ema_slow'] and prev['ema_fast'] <= prev['ema_slow']:
                side = 'long'
            elif regime == 'TREND_DOWN' and row['ema_fast'] < row['ema_slow'] and prev['ema_fast'] >= prev['ema_slow']:
                side = 'short'

            if side and stop_dist > 0:
                risk = equity * cfg['risk_per_trade']
                qty = min(risk / stop_dist, equity * cfg['leverage'] / row['close'])
                if qty > 0:
                    stop = row['close'] - stop_dist if side == 'long' else row['close'] + stop_dist
                    print(f"    ✅ TREND {side} qty={qty:.6f} stop={stop:.2f}")
                    r = exec_action(client, symbol, 'open_trend',
                                    {'side': side, 'qty': qty, 'stop': stop},
                                    inst, dry_run)
                    if r is not None or dry_run:
                        sym_state['trend'] = {
                            'side': side, 'entry': float(row['close']),
                            'qty': qty, 'stop': stop, 'bar': bar_idx,
                        }
                        decision_reason = f"{trans_reason}; open_{side}_ema_cross_atr_stop={stop:.2f}"
                        log_journal({'event': 'trend_open', 'symbol': symbol,
                                     'side': side, 'entry': float(row['close']),
                                     'qty': qty, 'stop': stop, 'reason': decision_reason})
            else:
                decision_reason = f"{trans_reason}; no_ema_cross_on_bar"
                print("    ⚠ tidak ada cross EMA bar ini")

        elif module == 'GRID':
            rlo = float(latest['range_low'])
            rhi = float(latest['range_high'])
            buys, sells = build_grid_levels(float(latest['close']), rlo, rhi, cfg)
            sym_state['grid'] = {
                'bounds': {'range_low': rlo, 'range_high': rhi},
                'buy_levels': [{'price': p, 'order_id': None, 'filled': False, 'qty': 0}
                               for p in buys],
                'sell_levels': [{'price': p} for p in sells],
                'tp_levels': [],
            }
            print(f"    ✅ GRID {len(buys)} buy, {len(sells)} sell (range {rlo:.2f}..{rhi:.2f})")
            sym_state = grid_place_initial(client, symbol, sym_state, cfg, inst, dry_run)
            decision_reason = f"{trans_reason}; grid_levels={len(buys)}_range={rlo:.2f}..{rhi:.2f}"
            log_journal({'event': 'grid_activate', 'symbol': symbol,
                         'levels': len(buys), 'range_low': rlo, 'range_high': rhi,
                         'reason': decision_reason})

    # ─── Trend management ───
    trend = sym_state.get('trend')
    if trend and tm.get('active') == 'TREND':
        side = trend['side']
        should_exit = False
        reason = ''
        exit_px = None
        if side == 'long':
            if latest['low'] <= trend['stop']:
                should_exit, reason, exit_px = True, 'trail_stop', trend['stop']
            elif regime == 'TREND_DOWN':
                should_exit, reason = True, 'regime_flip'
        elif side == 'short':
            if latest['high'] >= trend['stop']:
                should_exit, reason, exit_px = True, 'trail_stop', trend['stop']
            elif regime == 'TREND_UP':
                should_exit, reason = True, 'regime_flip'

        if should_exit:
            print(f"    🔴 TREND EXIT {reason}")
            exec_action(client, symbol, 'close_trend', {'side': side}, inst, dry_run)
            decision_code = f"TREND_EXIT_{reason.upper()}"
            decision_reason = f"exit_{side}_due_to_{reason}"
            log_journal({'event': 'trend_close', 'symbol': symbol,
                         'side': side, 'entry': trend['entry'],
                         'exit': exit_px or float(latest['close']),
                         'reason': reason})
            sym_state['trend'] = None
        else:
            new_stop = trend['stop']
            if side == 'long':
                new_stop = max(new_stop, latest['close'] - cfg['trail_atr_mult'] * latest['atr'])
            else:
                new_stop = min(new_stop, latest['close'] + cfg['trail_atr_mult'] * latest['atr'])
            if abs(new_stop - trend['stop']) > 1e-6:
                trend['stop'] = new_stop
                sym_state['trend'] = trend
                decision_reason = f"{decision_reason}; trail_stop_updated={new_stop:.2f}"
                print(f"    📈 trailing stop → {new_stop:.2f}")

    # ─── Grid sync ───
    if tm.get('active') == 'GRID' and sym_state.get('grid'):
        sym_state = grid_sync_fills(client, symbol, sym_state, cfg, inst, dry_run)

    _record_decision(symbol, sym_state, latest, cfg, decision_code, decision_reason)
    sym_state['last_ts'] = cur_ts
    return sym_state


# ═══════════════════════════════════════════════════════════════
# TEST CONNECTION
# ═══════════════════════════════════════════════════════════════
def test_connection(client, cfg):
    print("\n[TEST-CONNECTION]")
    print(f"  Mode: {cfg['mode']}, Demo header: {client.demo}")
    ok = True

    try:
        bal = client.get_balance()
        print(f"  Balance : {bal}")
    except Exception as e:
        print(f"  ❌ balance: {e}")
        ok = False

    try:
        tickers = client.get_tickers_all()
        print(f"  Tickers : {len(tickers)} pair")
    except Exception as e:
        print(f"  ❌ tickers: {e}")
        ok = False

    try:
        insts = client.get_instruments()
        print(f"  Instruments: {len(insts)} pair")
    except Exception as e:
        print(f"  ❌ instruments: {e}")
        ok = False

    print(f"  Telemetry: {client.telemetry}")

    print("\n[FEE-CHECK]")
    validate_fee(cfg)

    print(f"\n  {'✅ CONNECTION OK' if ok else '❌ ADA MASALAH'}")
    return ok


# ═══════════════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════════════
def main():
    p = argparse.ArgumentParser()
    p.add_argument('--test', action='store_true', help='Test connection + fee')
    p.add_argument('--scan', action='store_true', help='Scan universe, tampilkan ranking')
    p.add_argument('--once', action='store_true', help='1 siklus')
    p.add_argument('--loop', action='store_true', help='Loop terus')
    p.add_argument('--status', action='store_true', help='Lihat state')
    p.add_argument('--pause', action='store_true', help='Pause trading')
    p.add_argument('--resume', action='store_true', help='Resume dari halt/pause')
    p.add_argument('--close-all', action='store_true', help='Flatten semua posisi')
    p.add_argument('--reset', action='store_true', help='Reset state')
    p.add_argument('--dry-run', action='store_true', help='Tidak kirim order')
    p.add_argument('--demo', action='store_true', help='Kirim ke demo (paptrading:1)')
    p.add_argument('--live', action='store_true', help='HATI-HATI: kirim ke live')
    p.add_argument('--interval', type=int, default=None)
    p.add_argument('--strategy', choices=['auto', 'grid', 'trend'], default='auto')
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
        print("   Butuh: BITGET_DEMO_KEY/SECRET/PASS atau BITGET_API_KEY/...")
        sys.exit(1)

    client = BitgetClient(CFG)

    if args.test:
        sys.exit(0 if test_connection(client, CFG) else 1)

    if args.scan:
        picked = scan_universe(client, CFG, strategy=args.strategy,
                               max_symbols=CFG['screener_max_symbols'])
        sys.exit(0 if picked else 1)

    if args.status:
        st = load_state()
        print(json.dumps(st, indent=2, default=str))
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
        client.telemetry['consec_errors'] = 0
        client.telemetry['circuit_open_until'] = 0.0
        client.telemetry['manual_intervention_required'] = False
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
        try:
            inst_cache = get_instruments_cached(client)
        except Exception:
            inst_cache = {}
        for sym in st.get('symbols', []):
            print(f"Closing {sym}")
            inst = inst_cache.get(sym)
            exec_action(client, sym, 'cancel_all', {}, inst, dry_run)
            for side in ('long', 'short'):
                exec_action(client, sym, 'close_trend', {'side': side}, inst, dry_run)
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
        try:
            while True:
                try:
                    state = run_step(client, state, CFG, dry_run)
                except Exception as e:
                    print(f"  ❌ error: {e}")
                time.sleep(CFG['poll_interval_sec'])
        except KeyboardInterrupt:
            print("\n⏹  stop. state di bot_state.json")
    else:
        p.error('Pilih salah satu: --test / --scan / --once / --loop / --status / --pause / --resume / --close-all / --reset')


if __name__ == '__main__':
    main()
