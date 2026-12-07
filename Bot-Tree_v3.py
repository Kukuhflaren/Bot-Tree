"""
============================================================
BOT-TREE v3 — Demo-like-Live, Full Safety
============================================================
Semua perbaikan keamanan live + v3.2 full fix:
  1. Preset SL/TP di exchange (fallback plan-order)
  2. Daily loss limit + auto-halt
  3. Circuit breaker saat exchange down
  4. Startup reconciliation posisi
  5. Auto-flatten on restart (opsional)
  6. Rate limiting (10/s, 200/min)
  7. --test-telegram command
  8. Max exposure per symbol (lebih ketat)
  9. Max total exposure (lebih ketat)
 10. Daily PnL tracking + report
 11. Heartbeat telegram
 12. TP slippage tolerance
 13. Backup state .bak
 14. Log rotation 10MB
 15. Graceful shutdown (SIGTERM/SIGINT)
 16. Margin mode warning + default isolated
 17. Orphan position alert
  --- v3.2 full fixes ---
 18. close_position robust (error 25238 multi-fallback)
 19. Fill sync + cycle detection saat exchange TP
 20. Position flat → cycle complete + journal
 21. Default MARGIN_MODE=isolated
 22. Hard max symbols runtime limit
 23. Hold mode detection lebih stabil
 24. Risk-based position sizing (RISK_PER_TRADE)
 25. Trailing stop vs Grid conflict prevention
 26. Stale candle skip sebelum place order
 27. place_order 25238 auto-retry
 28. place_plan_order fallback tanpa posSide
 29. Inventory cap default lebih ketat (30%)
 30. Better logging posSide di order

Usage:
  python Bot-Tree_v3.py --test
  python Bot-Tree_v3.py --test-telegram
  python Bot-Tree_v3.py --scan
  python Bot-Tree_v3.py --scan-full
  python Bot-Tree_v3.py --diagnose
  # Output: tabel semua pair dengan ADX, ATR%, skor, alasan tolak
  
  python Bot-Tree_v3.py --once --dry-run
  python Bot-Tree_v3.py --once --demo
  python Bot-Tree_v3.py --loop --demo
  python Bot-Tree_v3.py --replay
  python Bot-Tree_v3.py --status
  python Bot-Tree_v3.py --pause / --resume
  python Bot-Tree_v3.py --close-all --demo
  python Bot-Tree_v3.py --reset
"""
import argparse
import base64
import hashlib
import hmac
import json
import math
import os
import random
import shutil
import signal
import sys
import threading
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
    'hold_mode_override': _env('HOLD_MODE', default='').lower(),  
     # 'hedge'|'one_way'|''

    # Modal & leverage
    'capital_usdt': _envf('MODAL', 40),
    'leverage': _envi('LEVERAGE', 10),
    'margin_mode': _env('MARGIN_MODE', default='isolated'),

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
    'max_atr_pct': _envf('MAX_ATR_PCT', 0.03),
    'scanner_only_mode': _envb('SCANNER_ONLY_MODE', False),
    'screener_max_symbols': _envi('SCREENER_MAX_SYMBOLS', 3),
    'hard_max_symbols': _envi('HARD_MAX_SYMBOLS', 5), 
    # hard limit runtime
    'screener_blacklist': _env('SCREENER_BLACKLIST', default='').split(','),
    'penyaring_vol_min_usdt': _envf('PENYARING_VOL_MIN_USDT', 50_000_000),
    'penyaring_top_volume': _envi('PENYARING_TOP_VOLUME', 20),
    'exclude_rwa': _envb('EXCLUDE_RWA', True),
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
    'max_inventory_pct': _envf('GRID_MAX_INV', 0.30),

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
    'exchange_sl': _envb('EXCHANGE_SL', True),
    'exchange_tp': _envb('EXCHANGE_TP', True),     
     # preset TP juga
    'stop_cooldown_bars': _envi('STOP_COOLDOWN_BARS', 6),
    'tp_min_pct': _envf('TP_MIN_PCT', 0.0015),
    'tp_slippage_tolerance_pct': _envf('TP_SLIPPAGE_TOLERANCE_PCT', 0.002),
    'sync_miss_limit': _envi('SYNC_MISS_LIMIT', 3),

    # Emergency halt
    'emergency_single_bar_pct': _envf('EMERGENCY_SINGLE_BAR_PCT', 0.20),
    'emergency_use_adaptive': _envb('EMERGENCY_USE_ADAPTIVE', True),
    'emergency_atr_mult': _envf('EMERGENCY_ATR_MULT', 10),
    'emergency_near_liq_dist': _envf('EMERGENCY_NEAR_LIQ_DIST', 0.05),
    'emergency_halt_after': _envb('EMERGENCY_HALT_AFTER', True),

    # Risk limits
    'max_total_dd': _envf('MAX_DD', 0.20),
    'daily_dd_limit': _envf('DAILY_DD_LIMIT', 0.05),
    'max_total_exposure_pct': _envf('MAX_TOTAL_EXPOSURE_PCT', 0.60),
    'max_per_symbol_exposure_pct': _envf('MAX_PER_SYMBOL_EXPOSURE_PCT', 0.35),

    # Circuit breaker & rate limit
    'circuit_threshold': _envi('CIRCUIT_THRESHOLD', 5),
    'circuit_cooldown_sec': _envf('CIRCUIT_COOLDOWN_SEC', 120),
    'rate_limit_per_sec': _envi('RATE_LIMIT_PER_SEC', 10),
    'rate_limit_per_min': _envi('RATE_LIMIT_PER_MIN', 200),

    # Feed & HTTP
    'feed_stale_sec': _envf('FEED_STALE_SEC', 60),
    'stale_skip_order': _envb('STALE_SKIP_ORDER', True),
    'http_max_retries': _envi('HTTP_MAX_RETRIES', 4),
    'http_backoff_base_sec': _envf('HTTP_BACKOFF_BASE_SEC', 0.5),
    'http_backoff_max_sec': _envf('HTTP_BACKOFF_MAX_SEC', 16.0),

    # Heartbeat & reports
    'heartbeat_interval_sec': _envi('HEARTBEAT_INTERVAL_SEC', 3600),
    'daily_report_hour': _envi('DAILY_REPORT_HOUR', 23),

    # Startup
    'startup_reconcile': _envb('STARTUP_RECONCILE', True),
    'auto_flatten_on_restart': _envb('AUTO_FLATTEN_ON_RESTART', False),
    'flatten_on_shutdown': _envb('FLATTEN_ON_SHUTDOWN', False),

    # State & journal
    'journal_max_size_mb': _envi('JOURNAL_MAX_SIZE_MB', 10),

    # Telegram
    'telegram_token': _env('TELEGRAM_TOKEN', default=''),
    'telegram_chat_id': _env('TELEGRAM_CHAT_ID', default=''),
}

# Normalisasi ATR% (pecahan)
for _k in ('min_atr_pct', 'max_atr_pct'):
    if CFG[_k] > 1:
        print(f"⚠ {_k.upper()}={CFG[_k]} terbaca sebagai persen → dipakai {CFG[_k] / 100:.4f}")
        CFG[_k] = CFG[_k] / 100.0

STATE_KINDS = ('dry', 'demo', 'live')
STATE_FILE = Path('bot_state_dry.json')
JOURNAL_FILE = Path('bot_journal.jsonl')


def use_state_file(kind):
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


# ═══════════════════════════════════════════════════════════════
# RATE LIMITER (token bucket)
# ═══════════════════════════════════════════════════════════════
class RateLimiter:
    def __init__(self, per_sec=10, per_min=200):
        self.per_sec = per_sec
        self.per_min = per_min
        self.sec_tokens = float(per_sec)
        self.min_tokens = float(per_min)
        self.last = time.monotonic()
        self.lock = threading.Lock()

    def acquire(self):
        with self.lock:
            now = time.monotonic()
            elapsed = now - self.last
            self.sec_tokens = min(self.per_sec, self.sec_tokens + elapsed * self.per_sec)
            self.min_tokens = min(self.per_min, self.min_tokens + elapsed * self.per_min / 60.0)
            self.last = now

            if self.sec_tokens < 1:
                wait = (1 - self.sec_tokens) / self.per_sec
                time.sleep(wait)
                self.sec_tokens = 1
            if self.min_tokens < 1:
                wait = (1 - self.min_tokens) * 60 / self.per_min
                time.sleep(wait)
                self.min_tokens = 1

            self.sec_tokens -= 1
            self.min_tokens -= 1


# ═══════════════════════════════════════════════════════════════
# JOURNAL + TELEGRAM
# ═══════════════════════════════════════════════════════════════
def log_journal(event):
    try:
        if JOURNAL_FILE.exists():
            size_mb = JOURNAL_FILE.stat().st_size / (1024 * 1024)
            if size_mb > CFG['journal_max_size_mb']:
                backup = JOURNAL_FILE.with_suffix(f'.{int(time.time())}.jsonl')
                JOURNAL_FILE.rename(backup)
                print(f"  📁 Journal rotated → {backup.name}")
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
        }, timeout=10)
    except Exception as e:
        print(f"  ⚠ telegram gagal: {e}")


def telegram_test():
    """Verifikasi token + chat_id benar."""
    if not (CFG['telegram_token'] and CFG['telegram_chat_id']):
        print("❌ TELEGRAM_TOKEN atau TELEGRAM_CHAT_ID kosong di .env")
        return False
    try:
        url = f"https://api.telegram.org/bot{CFG['telegram_token']}/getMe"
        r = requests.get(url, timeout=10)
        data = r.json()
        if not data.get('ok'):
            print(f"❌ Token invalid: {data.get('description', '?')}")
            return False
        print(f"✅ Bot: @{data['result'].get('username', '?')}")

        url2 = f"https://api.telegram.org/bot{CFG['telegram_token']}/sendMessage"
        msg = (f"🤖 Bot-Tree v3.1 test\n"
               f"Waktu: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
               f"Mode: {CFG['mode']}\n"
               f"Jika kamu lihat ini di Telegram, integrasi OK.")
        r2 = requests.post(url2, json={'chat_id': CFG['telegram_chat_id'], 'text': msg}, timeout=10)
        if not r2.json().get('ok'):
            print(f"❌ Chat ID invalid: {r2.json().get('description', '?')}")
            return False
        print("✅ Pesan test terkirim ke Telegram")
        return True
    except Exception as e:
        print(f"❌ Error: {e}")
        return False


# ═══════════════════════════════════════════════════════════════
# HELPER PARSING (Bitget UTA v3)
# ═══════════════════════════════════════════════════════════════
def _f(v, default=0.0):
    try:
        if v is None or v == '':
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def _as_list(d):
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
    d = Decimal(repr(float(x))).normalize()
    return format(d, 'f')


def to_interval(g):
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
    out = []
    for r in raw or []:
        try:
            out.append({'t': int(r[0]), 'o': float(r[1]), 'h': float(r[2]),
                        'l': float(r[3]), 'c': float(r[4]),
                        'v': float(r[5]) if len(r) > 5 else 0.0})
        except (TypeError, ValueError, IndexError):
            continue
    return out


def new_client_oid(prefix='bt'):
    return f"{prefix}{int(time.time() * 1000)}{random.randint(100, 999)}"


# ═══════════════════════════════════════════════════════════════
# BITGET CLIENT (circuit breaker + rate limit + SL/TP)
# ═══════════════════════════════════════════════════════════════
class BitgetClient:
    def __init__(self, cfg):
        self.cfg = cfg
        self.demo = cfg['mode'] == 'demo'
        self.session = requests.Session()
        self._time_offset_ms = 0
        self._time_offset_ts = 0.0
        self.rate_limiter = RateLimiter(cfg['rate_limit_per_sec'], cfg['rate_limit_per_min'])
        self.telemetry = {
            'total_requests': 0, 'retry_count': 0,
            'last_latency_ms': 0.0, 'max_latency_ms': 0.0,
            'consec_errors': 0, 'last_error': None,
            'circuit_opens': 0,
        }
        self.circuit_open_until = 0.0
        self._hold_mode = None
        self._hold_checked_at = 0.0
        self._inst_cache = {}
        self._inst_ts = 0.0
        self.sl_supported = True
        self.tp_supported = True

    def _sign(self, ts, method, path, query='', body=''):
        msg = ts + method.upper() + path + ('?' + query if query else '') + body
        mac = hmac.new(self.cfg['secret'].encode(), msg.encode(), hashlib.sha256)
        return base64.b64encode(mac.digest()).decode()

   def _get_server_offset_ms(self):
     """Cache offset ke server Bitget. Refresh tiap 1 jam."""
    if self._time_offset_ts > 0 and time.time() - self._time_offset_ts < 3600:
        return self._time_offset_ms
    # Try /api/v3/public/time
    try:
        r = self.session.get(self.cfg['base_url'] + '/api/v3/public/time', timeout=5)
        data = r.json()
        server_ms = int((data.get('data') or {}).get('serverTime', 0))
        if server_ms > 0:
            self._time_offset_ms = server_ms - int(time.time() * 1000)
            self._time_offset_ts = time.time()
            print(f"  ⏱  Server offset: {self._time_offset_ms:+d} ms")
            return self._time_offset_ms
    except Exception:
        pass
    # Fallback: Date header
    try:
        r = self.session.head(self.cfg['base_url'], timeout=5)
        date_str = r.headers.get('Date', '')
        if date_str:
            from email.utils import parsedate_to_datetime
            server_dt = parsedate_to_datetime(date_str)
            server_ms = int(server_dt.timestamp() * 1000)
            self._time_offset_ms = server_ms - int(time.time() * 1000)
            self._time_offset_ts = time.time()
            return self._time_offset_ms
    except Exception:
        pass
    return 0

    def _sleep_backoff(self, attempt):
        base = self.cfg['http_backoff_base_sec']
        cap = self.cfg['http_backoff_max_sec']
        delay = min(cap, base * (2 ** attempt)) + random.uniform(0, 0.3)
        self.telemetry['retry_count'] += 1
        time.sleep(delay)

    def _open_circuit(self, reason):
        self.circuit_open_until = time.time() + self.cfg['circuit_cooldown_sec']
        self.telemetry['circuit_opens'] += 1
        print(f"    🚨 CIRCUIT OPEN ({self.cfg['circuit_cooldown_sec']:.0f}s): {reason}")
        log_journal({'event': 'circuit_open', 'reason': reason,
                     'cooldown': self.cfg['circuit_cooldown_sec']})
        telegram_alert(f"🚨 Circuit breaker: {reason}",
                       'CRIT')

    def circuit_is_open(self):
        return time.time() < self.circuit_open_until

    def circuit_remaining(self):
        return max(0.0, self.circuit_open_until - time.time())

    def _request(self, method, path, params=None, body=None, retryable=True):
        if self.circuit_is_open():
            raise RuntimeError(
                f"Circuit open ({self.circuit_remaining():.0f}s) — skip {path}")

        self.rate_limiter.acquire()

        query = '&'.join(f'{k}={v}' for k, v in (params or {}).items())
        body_str = json.dumps(body, separators=(',', ':')) if body else ''
        url = self.cfg['base_url'] + path + ('?' + query if query else '')
        max_retries = self.cfg['http_max_retries'] if retryable else 0
        last_exc = None

        for attempt in range(max_retries + 1):
            ts = str(int(time.time() * 1000) + self._get_server_offset_ms())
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
                    self._sleep_backoff(attempt)
                    continue
                self.telemetry['consec_errors'] += 1
                if self.telemetry['consec_errors'] >= self.cfg['circuit_threshold']:
                    self._open_circuit(f'network errors ≥ {self.cfg["circuit_threshold"]}')
                raise last_exc

            lat = (time.perf_counter() - t0) * 1000
            self.telemetry['last_latency_ms'] = round(lat, 1)
            self.telemetry['max_latency_ms'] = max(self.telemetry['max_latency_ms'], lat)

            if r.status_code in (429, 500, 502, 503, 504):
                last_exc = RuntimeError(f'HTTP {r.status_code}')
                if attempt < max_retries:
                    self._sleep_backoff(attempt)
                    continue
                self.telemetry['consec_errors'] += 1
                if self.telemetry['consec_errors'] >= self.cfg['circuit_threshold']:
                    self._open_circuit(f'HTTP {r.status_code} × {self.cfg["circuit_threshold"]}')
                raise last_exc

            try:
                data = r.json()
            except ValueError:
                raise RuntimeError(f'HTTP {r.status_code}: bukan JSON')

            if r.status_code != 200 or str(data.get('code')) != '00000':
                msg = data.get('msg', r.text[:150]) if isinstance(data, dict) else r.text[:150]
                code = str(data.get('code', '?'))
                err = RuntimeError(f'API {code}: {msg}')
                if code in ('40014', '429', '50000', '50001') and attempt < max_retries:
                    self._sleep_backoff(attempt)
                    continue
                if code in ('40014', '429', '50000', '50001'):
                    self.telemetry['consec_errors'] += 1
                    if self.telemetry['consec_errors'] >= self.cfg['circuit_threshold']:
                        self._open_circuit(f'API {code} × {self.cfg["circuit_threshold"]}')
                else:
                    self.telemetry['consec_errors'] = 0
                raise err

            self.telemetry['consec_errors'] = 0
            return data.get('data')

        if last_exc:
            raise last_exc
        return None

    # ── Market ──
    def get_instruments(self):
        return _as_list(self._request('GET', '/api/v3/market/instruments',
                                      {'category': 'USDT-FUTURES'}))

    def set_inst_cache(self, inst_map):
        self._inst_cache = inst_map
        self._inst_ts = time.time()

    def get_instrument(self, symbol, max_age=900):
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
        interval = to_interval(granularity or self.cfg['granularity'])
        lim = min(int(limit or self.cfg['candle_limit']), 1000)
        d = _as_list(self._request('GET', '/api/v3/market/candles', {
            'category': 'USDT-FUTURES', 'symbol': symbol,
            'interval': interval, 'limit': str(lim),
        }))
        d = [r for r in d if isinstance(r, (list, tuple)) and len(r) >= 5]
        d.sort(key=lambda r: int(r[0]))
        return d

    # ── Account ──
    def get_settings(self):
        d = self._request('GET', '/api/v3/account/settings')
        return d if isinstance(d, dict) else {}

    def hold_mode(self, force=False):
        """Cache hold mode, refresh setiap 10 menit atau force."""
        if force or self._hold_mode is None or time.time() - self._hold_checked_at > 600:
            try:
                settings = self.get_settings()
                hm = str(settings.get('holdMode') or settings.get('posMode') or '').lower()
                if hm:
                    self._hold_mode = hm
                    self._hold_checked_at = time.time()
                elif self._hold_mode is None:
                    # Fallback: cek dari posisi yang ada
                    try:
                        positions = self.get_positions()
                        for p in positions:
                            if p.get('posSide') in ('long', 'short'):
                                self._hold_mode = 'hedge_mode'
                                self._hold_checked_at = time.time()
                                break
                    except Exception:
                        pass
            except Exception as e:
                if self._hold_mode is None:
                    print(f"    ⚠ hold mode tidak terbaca ({e}) — assume one-way")
                    self._hold_mode = 'one_way_mode'
                    self._hold_checked_at = time.time()
        return self._hold_mode

    def is_hedge(self):
        override = self.cfg.get('hold_mode_override', '')
        if override == 'hedge':
            return True
        if override in ('one_way', 'oneway'):
            return False
        hm = self.hold_mode()
        if hm is None:
            return False
        return 'hedge' in hm

    def get_assets(self):
        d = self._request('GET', '/api/v3/account/assets')
        return d if isinstance(d, dict) else {}

    def get_balance(self):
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

    # ── Orders ──
    def place_order(self, symbol, side, pos_side, order_type, qty,
                    price=None, tif='gtc', reduce_only=False, client_oid=None,
                    stop_loss=None, take_profit=None):
        body = {
            'category': 'USDT-FUTURES', 'symbol': symbol,
            'qty': fmt_num(qty), 'side': side,
            'orderType': order_type,
            'reduceOnly': 'yes' if reduce_only else 'no',
        }
        if order_type == 'limit':
            body['timeInForce'] = tif
        # posSide hanya dikirim di hedge mode, dan hindari konflik dengan reduceOnly di beberapa kasus
        if pos_side and self.is_hedge():
            body['posSide'] = pos_side
        if price is not None:
            body['price'] = fmt_num(price)
        if client_oid:
            body['clientOid'] = client_oid

        # Preset SL/TP inline (jika didukung)
        if stop_loss and self.sl_supported and not reduce_only:
            body['stopLoss'] = fmt_num(stop_loss)
        if take_profit and self.tp_supported and not reduce_only:
            body['takeProfit'] = fmt_num(take_profit)

        try:
            return self._request('POST', '/api/v3/trade/place-order', body=body, retryable=False)
        except RuntimeError as e:
            e_str = str(e)
            if not e_str.startswith('API '):
                raise  # error jaringan → jangan retry (avoid double order)

            # Error 25238 khusus: posSide + reduceOnly conflict
            if '25238' in e_str and reduce_only:
                body_retry = {k: v for k, v in body.items() if k != 'posSide'}
                try:
                    print(f"    ⚠ 25238 detected — retry tanpa posSide")
                    return self._request('POST', '/api/v3/trade/place-order', body=body_retry, retryable=False)
                except RuntimeError:
                    pass

            # Coba tanpa SL
            if 'stopLoss' in body:
                body_sl = {k: v for k, v in body.items() if k != 'stopLoss'}
                try:
                    res = self._request('POST', '/api/v3/trade/place-order', body=body_sl, retryable=False)
                    self.sl_supported = False
                    print(f"    ⚠ SL inline ditolak — fallback plan-order")
                    return res
                except RuntimeError:
                    pass
            # Coba tanpa TP
            if 'takeProfit' in body:
                body_tp = {k: v for k, v in body.items() if k != 'takeProfit'}
                try:
                    res = self._request('POST', '/api/v3/trade/place-order', body=body_tp, retryable=False)
                    self.tp_supported = False
                    print(f"    ⚠ TP inline ditolak — fallback plan-order")
                    return res
                except RuntimeError:
                    pass
            raise

    def place_plan_order(self, symbol, side, pos_side, plan_type, trigger_price,
                         qty, execute_price=None, reduce_only=True):
        """
        SL/TP via plan-order (cadangan jika inline tidak didukung).
        plan_type: 'pos_loss' | 'pos_profit'
        """
        body = {
            'category': 'USDT-FUTURES',
            'symbol': symbol,
            'planType': plan_type,
            'triggerPrice': fmt_num(trigger_price),
            'triggerType': 'mark_price',
            'side': side,
            'size': fmt_num(qty),
            'reduceOnly': 'yes' if reduce_only else 'no',
        }
        if self.is_hedge() and pos_side:
            body['posSide'] = pos_side
        if execute_price:
            body['executePrice'] = fmt_num(execute_price)
        try:
            return self._request('POST', '/api/v3/trade/place-plan-order', body=body, retryable=False)
        except RuntimeError as e:
            # Fallback tanpa posSide jika conflict
            if '25238' in str(e) or 'posSide' in str(e).lower():
                body.pop('posSide', None)
                try:
                    return self._request('POST', '/api/v3/trade/place-plan-order', body=body, retryable=False)
                except RuntimeError:
                    pass
            raise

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
        """Close posisi dengan fallback untuk menghindari error 25238 (posSide + reduceOnly)."""
        qty = 0.0
        for p in self.get_positions(symbol):
            if p.get('symbol') != symbol or pos_side_of(p) != pos_side:
                continue
            qty = pos_qty_of(p)
            break
        if qty <= 0:
            return None
        side = 'sell' if pos_side == 'long' else 'buy'

        # Attempt 1: normal (dengan posSide jika hedge)
        try:
            return self.place_order(symbol, side, pos_side, 'market', qty, reduce_only=True)
        except RuntimeError as e:
            err = str(e)
            # Error 25238: posSide and reduceOnly conflict
            if '25238' in err or ('posSide' in err.lower() and 'reduceOnly' in err.lower()):
                print(f"    ⚠ close {pos_side} kena 25238, coba tanpa posSide...")
                # Attempt 2: tanpa posSide (bekerja di beberapa mode UTA)
                try:
                    body = {
                        'category': 'USDT-FUTURES', 'symbol': symbol,
                        'qty': fmt_num(qty), 'side': side,
                        'orderType': 'market',
                        'reduceOnly': 'yes',
                    }
                    return self._request('POST', '/api/v3/trade/place-order', body=body, retryable=False)
                except RuntimeError as e2:
                    print(f"    ⚠ close tanpa posSide juga gagal: {e2}")
                    # Attempt 3: pakai plan-order / force close style
                    try:
                        body = {
                            'category': 'USDT-FUTURES', 'symbol': symbol,
                            'qty': fmt_num(qty), 'side': side,
                            'orderType': 'market',
                            'reduceOnly': 'yes',
                        }
                        if self.is_hedge():
                            body['posSide'] = pos_side
                        return self._request('POST', '/api/v3/trade/place-order', body=body, retryable=False)
                    except Exception as e3:
                        print(f"    ❌ close {pos_side} gagal total: {e3}")
                        raise e
            raise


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
# ANALYZER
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
    return str(inst.get('isRwa', '')).strip().upper() in ('YES', 'TRUE', '1')


def get_precision(inst):
    qty_prec, price_prec = 3, 2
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
    try:
        st = Decimal(str(step)) if step not in (None, '') else None
    except Exception:
        st = None
    # FIX: hanya pakai step jika LEBIH HALUS dari presisi (st ≤ 10^-prec)
    if st is not None and st > 0 and st <= Decimal(1).scaleb(-prec):
        n = (d / st).to_integral_value(rounding=rounding)
        if n * st > 0:
            d = n * st
    return float(d.quantize(Decimal(1).scaleb(-prec), rounding=rounding))


def snap_price(price, inst):
    _, pp = get_precision(inst)
    return _snap(price, pp, (inst or {}).get('priceMultiplier'), ROUND_HALF_UP)


def snap_qty(qty, inst):
    qp, _ = get_precision(inst)
    return _snap(qty, qp, (inst or {}).get('quantityMultiplier'), ROUND_DOWN)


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
    slot_notional = CFG['capital_usdt'] * CFG['qty_per_grid_pct'] * CFG['leverage']

    candidates = []
    stats = {'total': 0, 'stbl': 0, 'bl': 0, 'rwa': 0, 'vol': 0, 'data': 0, 'min': 0, 'spread': 0}
    rejected = {          # simpan contoh token yang ditolak
        'stablecoin': [], 'blacklist': [], 'rwa': [], 'vol': [],
        'data': [], 'spread': [], 'min': []
    }

    for symbol, inst in inst_map.items():
        stats['total'] += 1
        if not symbol.endswith('USDT'):
            continue
        base = symbol.replace('USDT', '').upper()

        if base in STABLECOIN:
            stats['stbl'] += 1
            if len(rejected['stablecoin']) < 5:
                rejected['stablecoin'].append(symbol)
            continue
        if base in blacklist:
            stats['bl'] += 1
            if len(rejected['blacklist']) < 5:
                rejected['blacklist'].append(symbol)
            continue
        if CFG['exclude_rwa'] and is_rwa_inst(inst) and base not in watchlist:
            stats['rwa'] += 1
            if len(rejected['rwa']) < 8:
                rejected['rwa'].append(symbol)
            continue

        t = ticker_map.get(symbol)
        if not t:
            stats['data'] += 1
            if len(rejected['data']) < 5:
                rejected['data'].append(symbol)
            continue

        vol24 = _f(t.get('turnover24h'))
        bid = _f(t.get('bid1Price'))
        ask = _f(t.get('ask1Price'))
        last = _f(t.get('lastPrice'))

        if vol24 < CFG['penyaring_vol_min_usdt']:
            stats['vol'] += 1
            if len(rejected['vol']) < 8:
                rejected['vol'].append(f"{symbol}({vol24/1e6:.1f}M)")
            continue
        if bid <= 0 or ask <= 0 or last <= 0:
            stats['data'] += 1
            if len(rejected['data']) < 5:
                rejected['data'].append(symbol)
            continue

        spread_bps = (ask - bid) / last * 10_000
        if spread_bps > CFG['max_spread_bps']:
            stats['spread'] += 1
            if len(rejected['spread']) < 5:
                rejected['spread'].append(f"{symbol}({spread_bps:.1f}bps)")
            continue

        min_notional = _f(inst.get('minOrderAmount')) or 5.0
        if min_notional > slot_notional * 0.9:
            stats['min'] += 1
            if len(rejected['min']) < 5:
                rejected['min'].append(symbol)
            continue
        qty_chk = snap_qty(slot_notional / last, inst)
        min_qty = _f(inst.get('minOrderQty'))
        if qty_chk <= 0 or (min_qty and qty_chk < min_qty):
            stats['min'] += 1
            if len(rejected['min']) < 5:
                rejected['min'].append(symbol)
            continue

        candidates.append({
            'symbol': symbol, 'base': base, 'last': last,
            'vol24': vol24, 'spread_bps': spread_bps,
        })

    # ===== PRINT RINGKASAN FILTER =====
    print(f"  Universe: {stats['total']} | stablecoin: {stats['stbl']} | blacklist: {stats['bl']} "
      f"| RWA: {stats['rwa']} | vol rendah: {stats['vol']} | spread: {stats['spread']} "
      f"| data kosong: {stats['data']} | min-notional: {stats['min']}")
    print(f"  Threshold aktif: vol≥${CFG['penyaring_vol_min_usdt']/1e6:.1f}M | "
      f"spread≤{CFG['max_spread_bps']}bps | "
      f"ATR {CFG['min_atr_pct']*100:.2f}–{CFG['max_atr_pct']*100:.2f}% | "
      f"skor≥{CFG['score_min']}")
    print(f"  Kandidat setelah filter awal: {len(candidates)} (dari {stats['total']})")

    # Tampilkan contoh token yang ditolak (biar gampang debug)
    if rejected['rwa']:
        print(f"    ↪ RWA contoh : {', '.join(rejected['rwa'][:6])}")
    if rejected['vol']:
        print(f"    ↪ Vol rendah : {', '.join(rejected['vol'][:6])}")
    if rejected['spread']:
        print(f"    ↪ Spread lebar: {', '.join(rejected['spread'][:5])}")
    if rejected['min']:
        print(f"    ↪ Min notional: {', '.join(rejected['min'][:5])}")

    candidates.sort(key=lambda x: x['vol24'], reverse=True)
    candidates = candidates[:CFG['penyaring_top_volume']]

    deep_ok = []
    deep_reject = {'candle': 0, 'analyze': 0, 'layak': 0, 'atr_low': 0, 'atr_high': 0}
    deep_reject_samples = []   # simpan alasan gagal

    for c in candidates:
        try:
            raw = client.get_candles(c['symbol'], limit=CFG['candle_limit'])
        except Exception:
            deep_reject['candle'] += 1
            continue
        if not raw or len(raw) < max(100, CFG['candle_limit'] // 2):
            deep_reject['candle'] += 1
            continue

        candles = parse_candles(raw)
        try:
            analysis = analyze_token(candles)
        except Exception as e:
            deep_reject['analyze'] += 1
            print(f"  ⚠ {c['symbol']}: analyze gagal ({e})")
            continue

        if not analysis['layak']:
            deep_reject['layak'] += 1
            if len(deep_reject_samples) < 8:
                alasan = analysis.get('alasan_tren') or analysis.get('label') or 'tidak layak'
                deep_reject_samples.append(f"{c['symbol']}({alasan})")
            continue

        atr_pct = (analysis['atr'] / analysis['harga']) if analysis['harga'] > 0 else 0
        if atr_pct < CFG['min_atr_pct']:
            deep_reject['atr_low'] += 1
            if len(deep_reject_samples) < 8:
                deep_reject_samples.append(f"{c['symbol']}(ATR {atr_pct*100:.2f}% < min)")
            continue
        if atr_pct > CFG['max_atr_pct']:
            deep_reject['atr_high'] += 1
            if len(deep_reject_samples) < 8:
                deep_reject_samples.append(f"{c['symbol']}(ATR {atr_pct*100:.2f}% > max)")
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
    print(f"    (gagal: candle={deep_reject['candle']} | analyze={deep_reject['analyze']} "
          f"| tidak layak={deep_reject['layak']} | ATR rendah={deep_reject['atr_low']} "
          f"| ATR tinggi={deep_reject['atr_high']})")
    if deep_reject_samples:
        print(f"    ↪ Contoh gagal: {', '.join(deep_reject_samples[:6])}")

    for a in deep_ok[:10]:
        print(f"    ✅ {a['symbol']:15s} score={a['final_score']:6.1f} "
              f"mode={a['mode']:6s} label={a['label']:8s} "
              f"atr={a['atr_pct']*100:5.2f}% adx={a['adx']:5.1f}")

    picked = [a['symbol'] for a in deep_ok[:CFG['screener_max_symbols']]]
    print(f"  PICKED: {picked}")
    return picked, {a['symbol']: a for a in deep_ok}

# ═══════════════════════════════════════════════════════════════
# SCAN FULL REPORT
# ═══════════════════════════════════════════════════════════════
def scan_full_report(client):
    print(f"\n{'═' * 75}")
    print(f"  FULL SCAN REPORT — semua token eligible")
    print(f"  Granularity: {CFG['granularity']} | Bars: {CFG['candle_limit']}")
    print(f"{'═' * 75}")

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
        print(f"  {i:>3} {sym:15s} {a.get('mode','?'):8s} {a.get('label','?'):10s} "
              f"{a.get('final_score', 0):>6.1f} {a.get('atr_pct', 0)*100:>5.2f}% "
              f"{a.get('adx', 0):>5.1f} {a.get('vol24', 0)/1e6:>9.1f}M "
              f"{a.get('spread_bps', 0):>6.1f}bps")

    print(f"{'─' * 75}")

    mode_count, label_count = {}, {}
    for sym in picked:
        m = analyses.get(sym, {}).get('mode', '?')
        lb = analyses.get(sym, {}).get('label', '?')
        mode_count[m] = mode_count.get(m, 0) + 1
        label_count[lb] = label_count.get(lb, 0) + 1

    print(f"\n  Breakdown: " + " | ".join(f"{k}={v}" for k, v in sorted(mode_count.items())))
    print(f"  Label: " + " | ".join(f"{k}={v}" for k, v in sorted(label_count.items())))
    print(f"\n{'═' * 75}\n")
    return picked, analyses


# ═══════════════════════════════════════════════════════════════
# STATE (dengan backup otomatis)
# ═══════════════════════════════════════════════════════════════
def load_state():
    if STATE_FILE.exists():
        try:
            st = json.loads(STATE_FILE.read_text(encoding='utf-8'))
            if isinstance(st, dict):
                return st
        except Exception as e:
            # Coba backup
            bak = STATE_FILE.with_suffix('.json.bak')
            if bak.exists():
                print(f"  ⚠ state corrupt ({e}), restore dari .bak")
                try:
                    return json.loads(bak.read_text(encoding='utf-8'))
                except Exception:
                    pass
            print(f"  ⚠ state corrupt ({e}) — start fresh")
    return {}


def save_state(state):
    """Backup .bak sebelum overwrite, tulis atomic."""
    to_save = {k: v for k, v in state.items() if not str(k).startswith('_')}
    content = json.dumps(to_save, indent=2, default=str)
    try:
        if STATE_FILE.exists():
            shutil.copy2(STATE_FILE, STATE_FILE.with_suffix('.json.bak'))
        tmp = STATE_FILE.with_suffix('.json.tmp')
        tmp.write_text(content, encoding='utf-8')
        tmp.replace(STATE_FILE)
    except Exception as e:
        print(f"  ⚠ save state gagal: {e}")


# ═══════════════════════════════════════════════════════════════
# DAILY STATS
# ═══════════════════════════════════════════════════════════════
def update_daily_stats(state, total_eq, cfg):
    """Track daily start equity, PnL, cycles. Return True jika limit breached."""
    today = datetime.now().date().isoformat()
    daily = state.setdefault('daily_stats', {})

    if today not in daily:
        # Reset hari baru
        daily.clear()
        daily[today] = {
            'start_equity': total_eq,
            'end_equity': total_eq,
            'cycles': 0,
            'trades': 0,
            'report_sent': False,
        }
        return False

    d = daily[today]
    d['end_equity'] = total_eq
    d['cycles'] = state.get('total_cycles', 0)
    d['trades'] = state.get('trade_count', 0)

    if not d.get('start_equity'):
        d['start_equity'] = total_eq
        return False

    pnl_pct = (total_eq - d['start_equity']) / d['start_equity'] if d['start_equity'] > 0 else 0

    if pnl_pct < -cfg['daily_dd_limit'] and not state.get('halted'):
        print(f"  🚨 DAILY LOSS LIMIT {pnl_pct:.2%} < -{cfg['daily_dd_limit']:.0%}")
        state['halted'] = True
        state['halted_reason'] = f'daily_dd_{pnl_pct:.2%}'
        log_journal({'event': 'daily_dd_limit', 'pnl_pct': pnl_pct,
                     'start_equity': d['start_equity'], 'end_equity': total_eq})
        telegram_alert(
            f"🚨 DAILY LOSS LIMIT: {pnl_pct:+.2%}\n"
            f"Start ${d['start_equity']:.2f} → Now ${total_eq:.2f}", 'CRIT')
        return True
    return False


def maybe_send_daily_report(state, cfg):
    """Kirim laporan harian sekali sehari (setelah jam tertentu)."""
    now = datetime.now()
    today = now.date().isoformat()
    daily = state.get('daily_stats', {}).get(today)
    if not daily or daily.get('report_sent'):
        return
    if now.hour < cfg['daily_report_hour']:
        return

    start = daily.get('start_equity', 0)
    end = daily.get('end_equity', 0)
    pnl = end - start
    pnl_pct = pnl / start * 100 if start > 0 else 0

    lines = [
        f"📊 DAILY REPORT {today}",
        f"Start: ${start:.2f} → End: ${end:.2f}",
        f"PnL: ${pnl:+.2f} ({pnl_pct:+.2f}%)",
        f"Cycles: {daily.get('cycles', 0)}",
        f"Trades: {daily.get('trades', 0)}",
    ]

    # Per symbol breakdown
    for sym, ss in state.get('sym_state', {}).items():
        g = ss.get('grid')
        if g and (g.get('cycles_completed', 0) > 0 or g.get('total_pnl', 0) != 0):
            lines.append(f"  {sym}: {g['cycles_completed']} cyc, ${g.get('total_pnl', 0):+.4f}")

    telegram_alert("\n".join(lines), 'INFO')
    log_journal({'event': 'daily_report', 'date': today,
                 'start': start, 'end': end, 'pnl': pnl, 'pnl_pct': pnl_pct})
    daily['report_sent'] = True


# ═══════════════════════════════════════════════════════════════
# HEARTBEAT
# ═══════════════════════════════════════════════════════════════
def maybe_send_heartbeat(state, client, cfg):
    """Kirim heartbeat setiap HEARTBEAT_INTERVAL_SEC."""
    last = state.get('last_heartbeat', 0)
    now = time.time()
    if now - last < cfg['heartbeat_interval_sec']:
        return

    try:
        positions = [p for p in client.get_positions() if pos_qty_of(p) > 0]
        pos_count = len(positions)
        cycles = state.get('total_cycles', 0)
        pnl = state.get('total_pnl', 0)
        eq = state.get('last_equity', 0)

        msg = (f"💓 Heartbeat\n"
               f"Equity: ${eq:.2f} | Cycles: {cycles} | PnL: ${pnl:+.4f}\n"
               f"Positions: {pos_count}")
        telegram_alert(msg, 'INFO')
        state['last_heartbeat'] = now
    except Exception as e:
        print(f"  ⚠ heartbeat gagal: {e}")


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
# STARTUP RECONCILIATION
# ═══════════════════════════════════════════════════════════════
def startup_reconciliation(client, state, cfg):
    """
    Baca posisi + open orders dari exchange saat startup.
    Deteksi orphan, isi state, halt jika perlu.
    """
    print("\n  🔄 STARTUP RECONCILIATION")
    try:
        positions = client.get_positions()
        orders = client.get_open_orders()
    except Exception as e:
        print(f"  ⚠ reconciliation gagal fetch: {e}")
        return state

    owned = set(state.get('symbols', [])) | set(state.get('picked', []))
    held = [p for p in positions
          if pos_qty_of(p) > 0 and p.get('symbol') in owned]
    ignored = [p for p in positions
         if pos_qty_of(p) > 0 and p.get('symbol') not in owned]

    if ignored:
        print(f"  ℹ  {len(ignored)} posisi manual di luar kelolaan bot — diabaikan")
        for p in ignored[:5]:
            print(f"     {p.get('symbol')} {pos_side_of(p)} qty={pos_qty_of(p):.6f}")
    
    print(f"  Posisi terbuka: {len(held)} | Open orders: {len(orders)}")

    if not held and not orders:
        print("  ✅ Tidak ada posisi/order lama — clean start")
        state['_reconciled'] = True
        return state

    # Ada posisi/order existing
    if cfg['auto_flatten_on_restart']:
        print(f"  🧹 AUTO_FLATTEN_ON_RESTART=true — flatten semua posisi & order")
        symbols = set()
        for p in held:
            symbols.add(p.get('symbol'))
        for o in orders:
            symbols.add(o.get('symbol'))
        for sym in symbols:
            if not sym:
                continue
            try:
                client.cancel_all(sym)
                for side in ('long', 'short'):
                    try:
                        client.close_position(sym, side)
                    except Exception:
                        pass
            except Exception as e:
                print(f"    ⚠ flatten {sym}: {e}")
        telegram_alert(f"🧹 Auto-flatten {len(symbols)} simbol on restart", 'WARN')
        state['_reconciled'] = True
        return state

    # Mode halt-on-orphan: review manual
    for p in held:
        qty = pos_qty_of(p)
        sym = p.get('symbol')
        side = pos_side_of(p)
        entry = _f(p.get('avgPrice'))
        ss = state.get('sym_state', {}).get(sym, {})
        grid = ss.get('grid')

        is_known = grid and any(
            l.get('filled') and (l.get('fill_price') or l.get('price'))
            for _, ls in (('long', grid.get('buy_levels', [])),
                          ('short', grid.get('sell_levels', [])))
            for l in ls
        )

        print(f"    ⚠ {sym} {side} qty={qty:.6f} entry=${entry:.6g} — "
              f"{'known state' if is_known else 'ORPHAN'}")

        if not is_known:
            log_journal({'event': 'orphan_position', 'symbol': sym,
                         'side': side, 'qty': qty, 'entry': entry})
            telegram_alert(
                f"🚨 ORPHAN POSITION: {sym} {side} qty={qty:.6f}\n"
                f"Bot tidak kenal posisi ini. Review manual sebelum resume.",
                'CRIT')
            state['halted'] = True
            state['halted_reason'] = f'orphan_position_{sym}'
            state['_reconciled'] = True
            return state

    state['_reconciled'] = True
    print("  ✅ Reconciliation selesai (semua posisi dikenal)")
    return state


# ═══════════════════════════════════════════════════════════════
# ORDER EXECUTION dengan SL/TP PRESET
# ═══════════════════════════════════════════════════════════════
def exec_order(client, symbol, side, pos_side, order_type, qty, price=None,
               reduce_only=False, dry_run=True, inst=None, stop_loss=None,
               take_profit=None, client_oid=None):
    qty_r = snap_qty(qty, inst)
    if qty_r <= 0:
        print(f"    ⚠ skip {symbol}: qty {qty:.8g} → 0 setelah pembulatan")
        return None

    price_r = snap_price(price, inst) if price else None
    sl_r = snap_price(stop_loss, inst) if stop_loss else None
    tp_r = snap_price(take_profit, inst) if take_profit else None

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
    tp_str = f' TP={fmt_num(tp_r)}' if tp_r else ''
    pos_str = f" posSide={pos_side}" if pos_side else ""
    print(f"    → {order_type.upper()} {side.upper()} {symbol} qty={fmt_num(qty_r)} {price_str}"
          f"{sl_str}{tp_str}{pos_str}{' reduceOnly' if reduce_only else ''}")

    if dry_run:
        return {'dry_run': True,
                'orderId': f"DRY-{int(time.time() * 1000)}-{random.randint(0, 999)}"}

    try:
        res = client.place_order(symbol, side, pos_side, order_type, qty_r,
                                 price=price_r, reduce_only=reduce_only,
                                 client_oid=client_oid,
                                 stop_loss=sl_r, take_profit=tp_r)
    except Exception as e:
        print(f"    ❌ ORDER REJECT: {e}")
        log_journal({'event': 'order_reject', 'symbol': symbol,
                     'side': side, 'qty': qty_r, 'error': str(e)})
        telegram_alert(f"ORDER REJECT {symbol} {side}: {e}", 'WARN')
        return None

    res = dict(res) if isinstance(res, dict) else {}
    if not res.get('orderId') and client_oid:
        res['orderId'] = _resolve_order_id(client, symbol, client_oid) or f'?{client_oid}'

    # Jika SL/TP inline tidak didukung (fallback), kirim plan-order terpisah
    if not dry_run and sl_r and not client.sl_supported:
        try:
            client.place_plan_order(symbol, 'sell' if side == 'buy' else 'buy',
                                    pos_side, 'pos_loss', sl_r, qty_r)
            print(f"    ✅ SL plan-order terpasang @ {fmt_num(sl_r)}")
        except Exception as e:
            print(f"    ⚠ SL plan-order gagal: {e}")
            telegram_alert(f"⚠ SL plan gagal {symbol}: {e}", 'WARN')

    if not dry_run and tp_r and not client.tp_supported:
        try:
            client.place_plan_order(symbol, 'sell' if side == 'buy' else 'buy',
                                    pos_side, 'pos_profit', tp_r, qty_r)
            print(f"    ✅ TP plan-order terpasang @ {fmt_num(tp_r)}")
        except Exception as e:
            print(f"    ⚠ TP plan-order gagal: {e}")

    return res


def _resolve_order_id(client, symbol, client_oid):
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


def emergency_close(client, state, symbol, dry_run):
    close_symbol_all(client, symbol, dry_run)
    reset_symbol_state(state, symbol)
    log_journal({'event': 'emergency_close', 'symbol': symbol, 'dry_run': dry_run})
    # Pastikan has_position false
    ss = state.get('sym_state', {}).get(symbol, {})
    ss['has_position'] = False


def reset_symbol_state(state, symbol, cooldown_bars=None):
    ss = state.setdefault('sym_state', {}).setdefault(symbol, {})
    ss['grid'] = None
    ss['grid_mode'] = None
    ss['trend'] = {}
    ss['has_position'] = False
    bars = CFG['stop_cooldown_bars'] if cooldown_bars is None else cooldown_bars
    ss['cooldown_until'] = time.time() + bars * granularity_to_seconds(CFG['granularity'])


def all_managed_symbols(client, state, positions=None, with_orders=True):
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
# GRID STATE
# ═══════════════════════════════════════════════════════════════
FILLED_STATES = ('filled', 'partially_filled', 'partial_filled', 'canceled', 'cancelled')


def make_level(price, order_id=None, client_oid=None):
    return {'price': price, 'order_id': order_id, 'client_oid': client_oid,
            'filled': False, 'filled_qty': 0.0, 'fill_price': None,
            'filled_at': None, 'miss': 0, 'tp_fail': 0, 'fail': 0}


def new_grid_state(mode, buy_levels, sell_levels, hl, hh, mid, atr_v=0.0):
    return {
        'mode': mode,
        'buy_levels': buy_levels,
        'sell_levels': sell_levels,
        'tp_levels': [],
        'range_low': hl, 'range_high': hh, 'mid': mid, 'atr': atr_v,
        'created_at': datetime.now().isoformat(),
        'cycles_completed': 0, 'total_pnl': 0.0,
        'flat_miss': {'long': 0, 'short': 0},
    }


def _entry_lists(grid):
    return (('long', grid.setdefault('buy_levels', [])),
            ('short', grid.setdefault('sell_levels', [])))


def grid_is_active(grid):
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
# GRID PLACEMENT dengan SL/TP PRESET
# ═══════════════════════════════════════════════════════════════
def place_entry(client, symbol, kind, price, tp_price, atr_v, cfg, inst, dry_run):
    """Pasang 1 entry limit dengan SL/TP preset + risk-based sizing."""
    # Risk-based sizing: gunakan RISK_PER_TRADE jika ATR tersedia
    if atr_v > 0 and cfg.get('risk_per_trade', 0) > 0:
        stop_dist = cfg['atr_stop_mult'] * atr_v
        risk_usdt = cfg['capital_usdt'] * cfg['risk_per_trade']
        qty_risk = risk_usdt / stop_dist if stop_dist > 0 else 0
        # Cap dengan slot biasa
        slot_value = cfg['capital_usdt'] * cfg['qty_per_grid_pct']
        qty_slot = (slot_value * cfg['leverage']) / price
        qty = min(qty_risk, qty_slot)
    else:
        slot_value = cfg['capital_usdt'] * cfg['qty_per_grid_pct']
        qty = (slot_value * cfg['leverage']) / price

    if kind == 'long':
        side, sl = 'buy', price - cfg['atr_stop_mult'] * atr_v
    else:
        side, sl = 'sell', price + cfg['atr_stop_mult'] * atr_v
    if not cfg['exchange_sl'] or atr_v <= 0 or sl <= 0:
        sl = None
    tp = tp_price if cfg['exchange_tp'] else None
    coid = new_client_oid()
    r = exec_order(client, symbol, side, kind, 'limit', qty, price,
                   dry_run=dry_run, inst=inst, stop_loss=sl,
                   take_profit=tp, client_oid=coid)
    if r is None:
        return None, coid
    return r.get('orderId'), coid


def place_grid_orders(client, symbol, analysis, cfg, inst, dry_run=True):
    mode = analysis['mode']
    arah = analysis['arah_trade']
    harga = analysis['harga']
    hl, hh, mid = analysis['HL'], analysis['HH'], analysis['mid']
    atr_v = analysis['atr']

    specs = []
    if mode == 'tren':
        if arah > 0:
            specs += [('long', px) for _, px in build_grid(1, harga, hl, hh, atr_v)]
        else:
            specs += [('short', px) for _, px in build_grid(-1, harga, hl, hh, atr_v)]
    elif mode == 'netral':
        if not client.is_hedge():
            print("    ⛔ Mode netral butuh HEDGE mode. Aktifkan di Bitget. Dilewati.")
            return new_grid_state(mode, [], [], hl, hh, mid, atr_v), 0
        specs += [('long', px) for _, px in build_grid(1, harga, hl, hh, atr_v, batas_atas=hh)]
        specs += [('short', px) for _, px in build_grid(-1, harga, hl, hh, atr_v, batas_bawah=hl)]

    # Pre-compute semua grid level untuk calculate_tp_price
    temp_grid = new_grid_state(mode, [], [], hl, hh, mid, atr_v)
    for kind, price in specs:
        (temp_grid['buy_levels'] if kind == 'long' else temp_grid['sell_levels']).append(
            make_level(price))

    buy_levels, sell_levels, n_placed = [], [], 0
    for kind, price in specs:
        tp_price = calculate_tp_price(price, temp_grid, is_long=(kind == 'long'))
        oid, coid = place_entry(client, symbol, kind, price, tp_price, atr_v,
                                cfg, inst, dry_run)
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
            if kind == 'long' and lvl['price'] >= harga:
                continue
            if kind == 'short' and lvl['price'] <= harga:
                continue

            tp_price = calculate_tp_price(lvl['price'], grid, is_long=(kind == 'long'))
            oid, coid = place_entry(client, symbol, kind, lvl['price'], tp_price,
                                    atr_v, cfg, inst, dry_run)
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
    min_pct = CFG['tp_min_pct']
    levels = sorted({l['price'] for _, ls in _entry_lists(grid) for l in ls
                     if l['price'] != entry_price})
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
    grid = sym_state.get('grid')
    if not grid or dry_run:
        return sym_state, 0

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

    # 1. Deteksi fill entry
    for kind, levels in _entry_lists(grid):
        for lvl in levels:
            oid = lvl.get('order_id')
            if not oid or lvl.get('filled'):
                continue
            if oid in open_ids:
                lvl['miss'] = 0
                continue
            hist = history_map.get(oid)
            if not hist:
                lvl['miss'] = lvl.get('miss', 0) + 1
                if lvl['miss'] >= miss_limit:
                    print(f"    ⚠ {kind.upper()} {str(oid)[:8]} hilang tanpa history — reset")
                    lvl.update(order_id=None, client_oid=None, miss=0)
                continue
            lvl['miss'] = 0
            status = order_status(hist)
            exec_qty = order_exec_qty(hist)
            if status in FILLED_STATES and exec_qty > 0:
                lvl['filled'] = True
                lvl['filled_qty'] = exec_qty
                lvl['fill_price'] = order_avg_price(hist) or lvl['price']
                lvl['filled_at'] = datetime.now().isoformat()
                print(f"    🟢 {kind.upper()} filled: {lvl['fill_price']:.6g} qty={exec_qty:.6g}")
            elif status in ('canceled', 'cancelled'):
                print(f"    ⚪ {kind.upper()} canceled: {lvl['price']:.6g}")
                lvl.update(order_id=None, client_oid=None)

    # 2. Pasang TP untuk filled HANYA jika exchange TP tidak didukung
    if not client.tp_supported:
        for kind, levels in _entry_lists(grid):
            for lvl in levels:
                if not lvl.get('filled') or lvl.get('tp_fail', 0) >= 5:
                    continue
                if any(tp.get('level_price') == lvl['price'] and tp.get('side') == kind
                       for tp in grid['tp_levels']):
                    continue
                _place_tp(client, symbol, grid, kind, lvl, cfg, inst, dry_run)

    # 3. Cek TP fills (baik dari plan-order maupun dari position yang sudah flat)
    # Jika tp_supported=True, exchange sudah handle TP → kita deteksi via posisi hilang + history
    if not client.tp_supported:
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
                    print(f"    ⚠ TP {str(oid)[:8]} hilang — dipasang ulang")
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
                fee_est = (tp['entry_price'] + exit_px) * exec_qty * (cfg['maker_bps'] / 10_000)
                net_pnl = pnl_gross - fee_est
                grid['total_pnl'] = grid.get('total_pnl', 0.0) + net_pnl
                sisa = tp['qty'] - exec_qty

                if sisa > tp['qty'] * 0.01:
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
                    reset_level(lvl)

            elif status in ('canceled', 'cancelled'):
                print(f"    ⚪ TP canceled: {tp['tp_price']:.6g} — akan dipasang ulang")
            else:
                remaining_tp.append(tp)

        grid['tp_levels'] = remaining_tp

    # 4. Rekonsiliasi posisi (lebih agresif + hitung cycle jika TP exchange)
    if not unknown_side:
        for kind, levels in _entry_lists(grid):
            has_filled = any(l.get('filled') for l in levels)
            has_tp = any(tp.get('side') == kind for tp in grid['tp_levels'])
            has_state = has_filled or has_tp

            if has_state and pos_qty[kind] <= 0:
                grid['flat_miss'][kind] = grid['flat_miss'].get(kind, 0) + 1
                # Lebih cepat trigger (1x saja sudah cukup untuk exchange TP)
                if grid['flat_miss'][kind] >= 1:
                    # Hitung PnL kasar dari filled levels yang sekarang flat
                    for lvl in levels:
                        if not lvl.get('filled'):
                            continue
                        entry_px = lvl.get('fill_price') or lvl['price']
                        qty = lvl.get('filled_qty', 0)
                        # Coba cari harga exit dari history (order terakhir yang reduce)
                        exit_px = entry_px  # fallback
                        # simple estimation: pakai mark dari terakhir atau mid
                        if grid.get('mid'):
                            exit_px = grid['mid']
                        if kind == 'long':
                            pnl_gross = (exit_px - entry_px) * qty
                        else:
                            pnl_gross = (entry_px - exit_px) * qty
                        fee_est = (entry_px + exit_px) * qty * (cfg['maker_bps'] + cfg['taker_bps']) / 20_000
                        net_pnl = pnl_gross - fee_est
                        grid['total_pnl'] = grid.get('total_pnl', 0.0) + net_pnl
                        cycles += 1
                        grid['cycles_completed'] = grid.get('cycles_completed', 0) + 1
                        print(f"    🔵 CYCLE (posisi flat): {kind} entry={entry_px:.6g} est_exit≈{exit_px:.6g} PnL≈${net_pnl:+.4f}")
                        log_journal({
                            'event': 'grid_cycle_complete', 'symbol': symbol,
                            'side': kind, 'entry': entry_px, 'exit': exit_px,
                            'qty': qty, 'pnl_net': round(net_pnl, 6), 'source': 'position_flat'
                        })
                        reset_level(lvl)

                    # Bersihkan TP residual
                    tp_ids = [tp.get('order_id') for tp in grid['tp_levels']
                              if tp.get('side') == kind and tp.get('order_id') in open_ids]
                    if tp_ids:
                        client.cancel_orders(symbol, tp_ids)
                    grid['tp_levels'] = [tp for tp in grid['tp_levels'] if tp.get('side') != kind]
                    grid['flat_miss'][kind] = 0
                    log_journal({'event': 'grid_side_flat', 'symbol': symbol, 'side': kind})
            else:
                grid['flat_miss'][kind] = 0

    # 5. Inventory cap
    inv_value = grid_inventory_value(grid)
    max_inv = max_inventory_value(cfg)
    if inv_value >= max_inv * 0.90:
        print(f"    🛡 Inventory cap: {inv_value:.2f} / {max_inv:.2f} — cancel pending")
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
    trend = sym_state.get('trend')
    if not isinstance(trend, dict) or 'side' in trend:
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
            trend.pop(side, None)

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
        return {'bar_return': bar_return, 'threshold_used': threshold,
                'fixed_thresh': fixed_thresh, 'adaptive_thresh': adaptive}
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
# EXPOSURE CHECK (fix #8 & #9)
# ═══════════════════════════════════════════════════════════════
def compute_total_exposure(client, state):
    """Total notional exposure saat ini (dari posisi aktual, bukan state)."""
    try:
        positions = client.get_positions()
    except Exception:
        return 0.0
    total = 0.0
    for p in positions:
        qty = pos_qty_of(p)
        mark = _f(p.get('markPrice'))
        if qty > 0 and mark > 0:
            total += qty * mark
    return total


def check_exposure_limits(client, state, symbol, new_notional, cfg):
    """Return (allowed: bool, reason: str)."""
    equity = state.get('last_equity', cfg['capital_usdt'])
    if equity <= 0:
        return False, 'equity_unknown'

    # Per symbol exposure
    try:
        positions = client.get_positions(symbol)
    except Exception:
        positions = []
    sym_exposure = sum(pos_qty_of(p) * _f(p.get('markPrice')) for p in positions
                        if pos_qty_of(p) > 0 and _f(p.get('markPrice')) > 0)

    max_sym = equity * cfg['leverage'] * cfg['max_per_symbol_exposure_pct']
    if sym_exposure + new_notional > max_sym:
        return False, f'per_symbol ({sym_exposure+new_notional:.2f} > {max_sym:.2f})'

    # Global exposure
    total = compute_total_exposure(client, state)
    max_total = equity * cfg['leverage'] * cfg['max_total_exposure_pct']
    if total + new_notional > max_total:
        return False, f'global ({total+new_notional:.2f} > {max_total:.2f})'

    return True, 'ok'



def is_candle_stale(candles, max_age_sec=None):
    if not candles:
        return True
    granularity_sec = granularity_to_seconds(CFG['granularity'])
    max_age = max_age_sec or (granularity_sec * 3)
    try:
        last_ts = candles[-1]['t']
        if last_ts > 1e12:
            last_ts = last_ts / 1000.0
        age = time.time() - last_ts
        return age > max_age
    except Exception:
        return True

 def send_scan_summary_telegram(picked, analyses, deep_reject, deep_reject_samples):
    """Kirim ringkasan scan ke Telegram (1 pesan per scan)."""
    if not (CFG['telegram_token'] and CFG['telegram_chat_id']):
        return
    lines = [f"📊 Scan @ {datetime.now().strftime('%H:%M:%S')}"]
    if picked:
        lines.append(f"✅ {len(picked)} eligible:")
        for sym in picked[:5]:
            a = analyses.get(sym, {})
            lines.append(f"  {sym} {a.get('mode','?')} skor={a.get('skor','?')}")
    else:
        lines.append("⚠️ 0 eligible")
    if deep_reject:
        gagal_str = (f"candle={deep_reject.get('candle',0)} "
                     f"analyze={deep_reject.get('analyze',0)} "
                     f"layak={deep_reject.get('layak',0)} "
                     f"atr_lo={deep_reject.get('atr_low',0)}")
        lines.append(f"❌ Gagal: {gagal_str}")
    if deep_reject_samples:
        lines.append(f"Contoh: {', '.join(deep_reject_samples[:3])}")
    telegram_alert("\n".join(lines), 'INFO')

# ═══════════════════════════════════════════════════════════════
# RUN STEP
# ═══════════════════════════════════════════════════════════════
def run_step(client, state, cfg, dry_run):
    kind = 'dry' if dry_run else cfg['mode']
    print(f"\n{'═' * 65}")
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] STEP  (mode={'DRY' if dry_run else cfg['mode'].upper()})")
    print(f"  Symbols aktif: {state.get('symbols', [])} | Halted: {state.get('halted', False)} | Paused: {state.get('paused', False)}")
    if state.get('run_kind') and state['run_kind'] != kind:
        print(f"  ⚠ State berasal dari mode '{state['run_kind']}', sekarang '{kind}' — state dibuang")
        for k in ('symbols', 'picked', 'sym_state', 'analyses', 'last_scan_ts', 'peak_equity'):
            state.pop(k, None)
    state['run_kind'] = kind

    # Circuit breaker check
    if client.circuit_is_open():
        print(f"  🚨 CIRCUIT OPEN ({client.circuit_remaining():.0f}s) — skip")
        display_positions(client)
        return state

    if state.get('paused'):
        print("  ⏸  PAUSED")
        return state

    if state.get('halted'):
        print(f"  ⏸  HALTED ({state.get('halted_reason', '?')}) — jalankan --resume")
        display_positions(client)
        return state

    # 1. EMERGENCY CHECK
    print("\n  [EMERGENCY CHECK]")
    try:
        positions_raw = client.get_positions()
    except Exception as e:
        print(f"  ⚠ get_positions gagal ({e}) — step dilewati")
        return state

    # FIX: hanya kelola simbol milik bot. Posisi manual di pair lain diabaikan.
    owned = set(state.get('symbols', [])) | set(state.get('picked', []))
    held_positions = [
        p for p in positions_raw
        if pos_qty_of(p) > 0 and p.get('symbol') in owned
    ]
    ignored = [p for p in positions_raw
           if pos_qty_of(p) > 0 and p.get('symbol') not in owned]
    if ignored:
        syms_ignored = ', '.join(p.get('symbol', '?') for p in ignored[:5])
        print(f"  ℹ  Posisi di luar kelolaan bot diabaikan: {syms_ignored}")
      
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

    # FIX: Refresh held positions setelah emergency
    try:
        positions_raw = client.get_positions()
        held_positions = [p for p in positions_raw if pos_qty_of(p) > 0]
    except Exception:
        pass

    # 2. EQUITY & DD
    total_eq = None
    try:
        total_eq = client.get_balance().get('USDT')
    except Exception as e:
        print(f"\n  ⚠ equity tidak terbaca ({e})")

    if total_eq and total_eq > 0:
        state['last_equity'] = total_eq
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

        # Daily loss limit
        if update_daily_stats(state, total_eq, cfg):
            for sym in sorted(all_managed_symbols(client, state)):
                emergency_close(client, state, sym, dry_run)
            save_state(state)
            return state

        maybe_send_daily_report(state, cfg)
        maybe_send_heartbeat(state, client, cfg)
    else:
        print("\n  ⚠ Equity tidak tersedia — DD check dilewati")

    # 3. RESCAN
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
        send_scan_summary_telegram(picked, analyses, deep_reject, deep_reject_samples)
        held = all_managed_symbols(client, state, positions=held_positions)
        extra = sorted(held - set(picked))
        if extra:
            print(f"  🔗 Tetap dikelola: {extra}")
        state['symbols'] = list(dict.fromkeys(list(picked) + extra))

        if not state['symbols']:
            print("  ⚠ Tidak ada simbol eligible")
            save_state(state)
            return state

    symbols = list(state.get('symbols', []))
    hard_max = CFG.get('hard_max_symbols', 3)
    if len(symbols) > hard_max:
        # Prioritaskan yang sudah punya posisi/grid
        active = []
        idle = []
        for s in symbols:
            ss = state.get('sym_state', {}).get(s, {})
            if ss.get('has_position') or grid_is_active(ss.get('grid')):
                active.append(s)
            else:
                idle.append(s)
        symbols = (active + idle)[:hard_max]
        print(f"  ⚠ Hard limit {hard_max} symbols — dipotong ke: {symbols}")
    picked_set = set(state.get('picked', symbols))
    print(f"\n  Trading {len(symbols)} symbols: {symbols}")

    # SCANNER ONLY MODE
    if cfg.get('scanner_only_mode'):
        print(f"\n  🔍 SCANNER ONLY MODE — tidak place order")
        print(f"  {len(symbols)} token lolos filter:")
        for i, sym in enumerate(symbols, 1):
            a = state.get('analyses', {}).get(sym, {})
            atr_pct = (a.get('atr', 0) / a.get('harga', 1) * 100) if a.get('harga') else 0
            print(f"    {i:2d}. {sym:15s} mode={a.get('mode','?'):6s} "
                  f"label={a.get('label','?'):8s} skor={a.get('skor',0):5.1f} "
                  f"atr={atr_pct:5.2f}%")
        state['bar_count'] = state.get('bar_count', 0) + 1
        state['last_run'] = datetime.now().isoformat()
        save_state(state)
        return state

    # 4. PER SIMBOL
    for symbol in symbols:
        sym_state = state.setdefault('sym_state', {}).setdefault(symbol, {})
        try:
            inst = client.get_instrument(symbol)
            if not inst:
                print(f"\n  ── {symbol} ── instrumen tidak ditemukan")
                continue

            print(f"\n  ── {symbol} ──")

            if sym_state.get('grid'):
                sym_state, cycles = sync_grid_fills(client, symbol, sym_state, cfg, inst, dry_run)
                if cycles > 0:
                    print(f"    ✅ {cycles} cycle(s)")

            candles = parse_candles(client.get_candles(symbol, limit=cfg['candle_limit']))
            if len(candles) < max(100, cfg['candle_limit'] // 2):
                print(f"    ⚠ candle kurang ({len(candles)})")
                continue
            if CFG.get('stale_skip_order', True) and is_candle_stale(candles):
                print(f"    ⚠ candle stale — skip entry baru (sync & trail tetap jalan)")
                # sync sudah dipanggil di atas, cukup skip placement
                continue
            analysis = analyze_token(candles)

            print(f"    mode={analysis['mode']} label={analysis['label']} "
                  f"adx={analysis['adx']:.1f} skor={analysis['skor']}")

            # Trailing stop hanya jika TIDAK ada grid inventory aktif
            # (hindari konflik cancel order antara trailing & grid TP)
            g_check = sym_state.get('grid')
            if not (g_check and grid_has_inventory(g_check)):
                sym_state = update_trailing_stop(client, symbol, analysis, sym_state,
                                                 cfg, inst, dry_run)
            else:
                # Update has_position saja
                try:
                    positions = client.get_positions(symbol)
                    sym_state['has_position'] = any(pos_qty_of(p) > 0 for p in positions)
                except Exception:
                    pass

            if sym_state.get('grid') and not grid_is_active(sym_state['grid']):
                print("    🧹 Grid kosong — dibersihkan")
                sym_state['grid'] = None
                sym_state['grid_mode'] = None

            if symbol not in picked_set:
                g_old = sym_state.get('grid')
                if g_old and not grid_has_inventory(g_old) and not sym_state.get('has_position'):
                    print("    ↘ di luar scan & tanpa posisi — batalkan sisa")
                    if not dry_run:
                        client.cancel_all(symbol)
                    sym_state['grid'] = None
                    sym_state['grid_mode'] = None
                else:
                    print("    ↘ di luar scan terbaru — no new entry")
                continue

            if not analysis['layak']:
                print(f"    ⏭  Tidak layak ({analysis['alasan_tren']})")
                continue

            if time.time() < sym_state.get('cooldown_until', 0):
                sisa = int(sym_state['cooldown_until'] - time.time())
                print(f"    ⏳ Cooldown ({sisa}s)")
                continue

            grid = sym_state.get('grid')
            new_mode = analysis['mode']

            if grid:
                if sym_state.get('grid_mode') == new_mode:
                    if dry_run:
                        print(f"    ⏭  Grid {new_mode} aktif (dry-run)")
                    else:
                        replenish_grid(client, symbol, sym_state, analysis, cfg, inst, dry_run)
                        print(f"    ⏭  Grid {new_mode} aktif")
                    continue

                if grid_has_inventory(grid) or sym_state.get('has_position'):
                    print(f"    ⏭  Mode {sym_state.get('grid_mode')}→{new_mode} "
                          f"tapi masih ada posisi — tunggu")
                    continue

                print(f"    🔄 Mode {sym_state.get('grid_mode')}→{new_mode}")
                if not dry_run:
                    client.cancel_all(symbol)
                sym_state['grid'] = None

            # Cek exposure sebelum place grid (fix #8 & #9)
            slot_notional = cfg['capital_usdt'] * cfg['qty_per_grid_pct'] * cfg['leverage']
            n_levels = len(analysis['grid'])
            total_new = slot_notional * n_levels
            allowed, reason = check_exposure_limits(client, state, symbol, total_new, cfg)
            if not allowed:
                print(f"    ⛔ Exposure limit: {reason}")
                continue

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
                print("    ⚠ 0 order — dicoba lagi step berikutnya")

        except Exception as e:
            print(f"  ❌ {symbol}: {e}")
            log_journal({'event': 'symbol_error', 'symbol': symbol, 'error': str(e)})
        finally:
            state['sym_state'][symbol] = sym_state

    # Bersihkan simbol selesai
    keep = []
    for s in state.get('symbols', []):
        ss = state['sym_state'].get(s, {})
        if s in picked_set or grid_is_active(ss.get('grid')) or ss.get('has_position'):
            keep.append(s)
        else:
            state['sym_state'].pop(s, None)
    state['symbols'] = keep

    # 5. SUMMARY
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

    print(f"\n  Summary: {total_cycles} cycles | PnL ${total_pnl:+.4f}")
    return state


# ═══════════════════════════════════════════════════════════════
# GRACEFUL SHUTDOWN
# ═══════════════════════════════════════════════════════════════
_shutdown_requested = False
_shutdown_state = None
_shutdown_client = None
_shutdown_dry_run = True


def _handle_signal(signum, frame):
    global _shutdown_requested
    print(f"\n⏹  Signal {signum} — graceful shutdown")
    _shutdown_requested = True


def graceful_shutdown():
    """Dipanggil setelah loop berhenti."""
    global _shutdown_client, _shutdown_state, _shutdown_dry_run
    if not _shutdown_state or not _shutdown_client:
        return
    print("\n  🔄 Shutdown handler...")
    telegram_alert("⏹ Bot stopping", 'INFO')
    if CFG['flatten_on_shutdown'] and not _shutdown_dry_run:
        print("  🧹 FLATTEN_ON_SHUTDOWN=true — flatten semua posisi")
        syms = sorted(all_managed_symbols(_shutdown_client, _shutdown_state))
        for sym in syms:
            emergency_close(_shutdown_client, _shutdown_state, sym, False)
    save_state(_shutdown_state)
    print("  ✅ State tersimpan")


# ═══════════════════════════════════════════════════════════════
# TEST CONNECTION
# ═══════════════════════════════════════════════════════════════
def test_connection(client, cfg):
    print("\n[TEST-CONNECTION]")
    print(f"  Mode: {cfg['mode']} | Demo: {client.demo}")
    print(f"  Granularity: {cfg['granularity']} (interval={to_interval(cfg['granularity'])})")
    print(f"  Leverage: {cfg['leverage']}x | Modal: {cfg['capital_usdt']} USDT")
    print(f"  Margin mode: {cfg['margin_mode']}")

    if cfg['margin_mode'] == 'crossed':
        print("  ⚠ MARGIN CROSSED: satu posisi rugi bisa likuidasi seluruh akun")
        print("     Sangat disarankan MARGIN_MODE=isolated untuk live")
    else:
        print("  ✅ Margin mode: isolated (lebih aman)")
    print(f"  Max symbols: {cfg['screener_max_symbols']}")
    print(f"  ATR% filter: {cfg['min_atr_pct']:.2%} .. {cfg['max_atr_pct']:.2%}")
    print(f"  Daily DD limit: {cfg['daily_dd_limit']:.2%}")
    print(f"  Total exposure cap: {cfg['max_total_exposure_pct']:.2%}")
    print(f"  Circuit: {cfg['circuit_threshold']} errors → {cfg['circuit_cooldown_sec']}s")
    print(f"  Rate limit: {cfg['rate_limit_per_sec']}/s, {cfg['rate_limit_per_min']}/min")
    print(f"  SL exchange: {'ON' if cfg['exchange_sl'] else 'OFF'} | "
          f"TP exchange: {'ON' if cfg['exchange_tp'] else 'OFF'}")
    print(f"  Heartbeat: every {cfg['heartbeat_interval_sec']}s")

    ok = True

    try:
        bal = client.get_balance()
        print(f"\n  Equity: {bal}")
        if not bal.get('USDT'):
            print("  ⚠ equity USDT tidak terbaca")
    except Exception as e:
        print(f"  ❌ balance: {e}")
        ok = False

    try:
        hm = client.hold_mode(force=True)
        hedge = client.is_hedge()
        print(f"  Hold mode: {hm or '(tidak terbaca)'} → {'HEDGE' if hedge else 'ONE-WAY'}")
        if not hedge and cfg.get('hold_mode_override') == '':
            print("  ⚠ ONE-WAY mode: mode netral tidak akan jalan. "
                  "Set HOLD_MODE=one_way di .env untuk eksplisit")
    except Exception as e:
        print(f"  ⚠ hold mode: {e}")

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

    try:
        hist = client.get_history_orders('BTCUSDT', limit=5)
        print(f"  History: {len(hist)} records")
    except Exception as e:
        print(f"  ❌ history: {e}")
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

    if cfg['telegram_token'] and cfg['telegram_chat_id']:
        print(f"  Telegram: configured")
    else:
        print(f"  Telegram: NOT configured (opsional, tapi sangat disarankan)")

    print(f"\n  {'✅ CONNECTION OK' if ok else '❌ ADA MASALAH'}")
    return ok

 def cmd_diagnose(client):
    """Diagnosa semua pair demo tanpa place order. Print tabel lengkap."""
    insts = client.get_instruments()
    tickers = client.get_tickers_all()
    ticker_map = {t['symbol']: t for t in tickers if t.get('symbol')}

    print(f"\n{'═'*100}")
    print(f"  DIAGNOSE — semua pair Bitget Demo")
    print(f"  Granularity: {CFG['granularity']} | Bars: {CFG['candle_limit']}")
    print(f"  Filter: vol≥${CFG['penyaring_vol_min_usdt']/1e6:.1f}M | "
          f"spread≤{CFG['max_spread_bps']}bps | "
          f"ATR {CFG['min_atr_pct']*100:.2f}–{CFG['max_atr_pct']*100:.2f}% | "
          f"skor≥{CFG['score_min']}")
    print(f"{'═'*100}")
    print(f"  {'Symbol':14s} {'Vol(M)':>8s} {'Spr':>5s} {'ATR%':>6s} {'ADX':>5s} {'Skor':>5s} {'Mode':8s} {'Layak':6s} Alasan")
    print(f"{'─'*100}")

    ok_count = 0
    for inst in insts:
        sym = inst.get('symbol')
        if not sym or not sym.endswith('USDT'):
            continue
        base = sym.replace('USDT', '').upper()

        if base in STABLECOIN:
            print(f"  {sym:14s} {'-':>8s} {'-':>5s} {'-':>6s} {'-':>5s} {'-':>5s} {'-':8s} {'NO':6s} stablecoin")
            continue
        if CFG['exclude_rwa'] and is_rwa_inst(inst):
            print(f"  {sym:14s} {'-':>8s} {'-':>5s} {'-':>6s} {'-':>5s} {'-':>5s} {'-':8s} {'NO':6s} RWA")
            continue

        t = ticker_map.get(sym)
        if not t:
            print(f"  {sym:14s} {'-':>8s} {'-':>5s} {'-':>6s} {'-':>5s} {'-':>5s} {'-':8s} {'NO':6s} no ticker")
            continue

        vol24 = _f(t.get('turnover24h'))
        bid = _f(t.get('bid1Price'))
        ask = _f(t.get('ask1Price'))
        last = _f(t.get('lastPrice'))
        vol_m = vol24 / 1e6
        spread_bps = ((ask - bid) / last * 10000) if last > 0 else 0

        if vol24 < CFG['penyaring_vol_min_usdt']:
            print(f"  {sym:14s} {vol_m:>7.2f}M {spread_bps:>4.1f} {'-':>6s} {'-':>5s} {'-':>5s} {'-':8s} {'NO':6s} vol {vol_m:.2f}M < {CFG['penyaring_vol_min_usdt']/1e6:.1f}M")
            continue
        if spread_bps > CFG['max_spread_bps']:
            print(f"  {sym:14s} {vol_m:>7.2f}M {spread_bps:>4.1f} {'-':>6s} {'-':>5s} {'-':>5s} {'-':8s} {'NO':6s} spread {spread_bps:.1f}bps > {CFG['max_spread_bps']}")
            continue

        try:
            raw = client.get_candles(sym, limit=CFG['candle_limit'])
            if not raw or len(raw) < 100:
                print(f"  {sym:14s} {vol_m:>7.2f}M {spread_bps:>4.1f} {'-':>6s} {'-':>5s} {'-':>5s} {'-':8s} {'NO':6s} candle<100")
                continue
            candles = parse_candles(raw)
            a = analyze_token(candles)
        except Exception as e:
            print(f"  {sym:14s} {vol_m:>7.2f}M {spread_bps:>4.1f} {'-':>6s} {'-':>5s} {'-':>5s} {'-':8s} {'NO':6s} err {str(e)[:30]}")
            continue

        atr_pct = (a['atr'] / a['harga']) * 100 if a['harga'] > 0 else 0
        reasons = []
        if not a['layak']:
            reasons.append(a.get('alasan_tren', 'tidak layak'))
        if atr_pct < CFG['min_atr_pct'] * 100:
            reasons.append(f"ATR {atr_pct:.2f}% < {CFG['min_atr_pct']*100:.2f}%")
        if atr_pct > CFG['max_atr_pct'] * 100:
            reasons.append(f"ATR {atr_pct:.2f}% > {CFG['max_atr_pct']*100:.2f}%")
        if a['skor'] < CFG['score_min']:
            reasons.append(f"skor {a['skor']} < {CFG['score_min']}")

        layak = a['layak'] and not reasons
        if layak:
            ok_count += 1
        tag = 'YES' if layak else 'NO'
        print(f"  {sym:14s} {vol_m:>7.2f}M {spread_bps:>4.1f} {atr_pct:>5.2f}% {a['adx']:>5.1f} {a['skor']:>5d} {a['mode']:8s} {tag:6s} {', '.join(reasons) if reasons else 'OK'}")

    print(f"{'═'*100}")
    print(f"  Layak: {ok_count} pair")
    print(f"{'═'*100}\n")

 def cmd_replay(client, symbol=None):
    """Replay analyze_token pada 1000 candle terakhir. Berapa kali lolos?"""
    symbols = [symbol] if symbol else list(load_state().get('symbols', []))
    if not symbols:
        print("❌ Tidak ada simbol. Pakai --replay BTCUSDT atau jalankan --scan dulu.")
        return

    for sym in symbols:
        print(f"\n{'═'*70}")
        print(f"  REPLAY: {sym}")
        print(f"{'═'*70}")
        try:
            raw = client.get_candles(sym, limit=1000)
            if len(raw) < 250:
                print(f"  ⚠ candle hanya {len(raw)}, butuh ≥250")
                continue
            candles = parse_candles(raw)

            lookback = 200
            stats = {'tren': 0, 'netral': 0, 'skip': 0, 'total': 0}
            contoh_lolos = []

            for i in range(lookback, len(candles)):
                window = candles[i-lookback:i+1]
                try:
                    a = analyze_token(window)
                    stats['total'] += 1
                    stats[a['mode']] = stats.get(a['mode'], 0) + 1
                    if a['layak']:
                        contoh_lolos.append((candles[i]['t'], a['mode'], a['skor']))
                except Exception:
                    continue

            total = stats['total']
            pass_count = stats['tren'] + stats['netral']
            pct = (pass_count / total * 100) if total > 0 else 0

            print(f"  Total window    : {total}")
            print(f"  Pass tren       : {stats['tren']}")
            print(f"  Pass netral     : {stats['netral']}")
            print(f"  Skip            : {stats['skip']}")
            print(f"  Pass rate       : {pct:.1f}%")
            print(f"  Window lolos    : {len(contoh_lolos)}")
            if contoh_lolos[:5]:
                print(f"  5 contoh:")
                for ts, mode, skor in contoh_lolos[:5]:
                    dt = datetime.fromtimestamp(ts/1000).strftime('%Y-%m-%d %H:%M')
                    print(f"    {dt} | {mode} skor={skor}")
        except Exception as e:
            print(f"  ❌ Error: {e}")


# ═══════════════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════════════
def main():
    global _shutdown_state, _shutdown_client, _shutdown_dry_run, _shutdown_requested

    p = argparse.ArgumentParser()
    p.add_argument('--test', action='store_true')
    p.add_argument('--test-telegram', action='store_true')
    p.add_argument('--scan', action='store_true')
    p.add_argument('--scan-full', action='store_true')
    p.add_argument('--diagnose', action='store_true', help='Diagnosa semua pair tanpa order')
    p.add_argument('--once', action='store_true')
    p.add_argument('--loop', action='store_true')
    p.add_argument('--replay', nargs='?', const='', default=None, help='Replay simbol atau semua simbol state')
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

    if args.test_telegram:
        sys.exit(0 if telegram_test() else 1)

    if args.reset:
        kinds = [explicit] if explicit else list(STATE_KINDS)
        removed = []
        for k in kinds:
            f = Path(f'bot_state_{k}.json')
            if f.exists():
                f.unlink()
                removed.append(f.name)
            b = Path(f'bot_state_{k}.json.bak')
            if b.exists():
                b.unlink()
        legacy = Path('bot_state.json')
        if not explicit and legacy.exists():
            legacy.unlink()
            removed.append(legacy.name)
        print(f"🗑  reset: {', '.join(removed) if removed else '(kosong)'}")
        sys.exit(0)

    CFG['api_key'], CFG['secret'], CFG['passphrase'] = credentials_for(CFG['mode'])
    if not (CFG['api_key'] and CFG['secret'] and CFG['passphrase']):
        print("❌ Kredensial tidak lengkap di .env")
        sys.exit(1)

    client = BitgetClient(CFG)
    run_kind = 'dry' if dry_run else CFG['mode']
    control_kind = explicit or CFG['mode']

    if args.test:
        sys.exit(0 if test_connection(client, CFG) else 1)

    if args.scan:
        picked, _ = screen_universe(client)
        sys.exit(0 if picked else 1)

    if args.scan_full:
        scan_full_report(client)
        sys.exit(0)
      
    if args.diagnose:
        cmd_diagnose(client)
        sys.exit(0)

    if args.status:
        use_state_file(control_kind)
        print(f"(state: {STATE_FILE.name})")
        print(json.dumps(load_state(), indent=2, default=str))
        display_positions(client)
        sys.exit(0)

    if args.replay is not None:
        cmd_replay(client, args.replay or None)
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
        client.circuit_open_until = 0.0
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
        print("✅ all closed" if not dry_run else "✅ dry-run")
        sys.exit(0)

    state = load_state()

    if args.once:
        if CFG['startup_reconcile'] and not state.get('_reconciled'):
            state = startup_reconciliation(client, state, CFG)
            save_state(state)
            if state.get('halted'):
                print("⏸  Halted setelah reconciliation")
                sys.exit(1)
        run_step(client, state, CFG, dry_run)
        print("\n✅ Selesai (--once)")

    elif args.loop:
        print(f"\n🔁 Loop {CFG['poll_interval_sec']}s (Ctrl+C stop)")

        # Install signal handlers
        signal.signal(signal.SIGINT, _handle_signal)
        signal.signal(signal.SIGTERM, _handle_signal)

        # Startup reconciliation
        if CFG['startup_reconcile'] and not state.get('_reconciled'):
            state = startup_reconciliation(client, state, CFG)
            save_state(state)
            if state.get('halted'):
                print(f"⏸  Halted setelah reconciliation: {state.get('halted_reason')}")
                sys.exit(1)

        _shutdown_state = state
        _shutdown_client = client
        _shutdown_dry_run = dry_run

        telegram_alert(
            f"🤖 Bot started\n"
            f"Mode: {'DRY' if dry_run else CFG['mode'].upper()}\n"
            f"Symbols: {CFG['screener_max_symbols']}\n"
            f"Equity: ${state.get('last_equity', 0):.2f}",
            'INFO')

        try:
            while not _shutdown_requested:
                try:
                    state = run_step(client, state, CFG, dry_run)
                    _shutdown_state = state
                except Exception as e:
                    print(f"  ❌ error: {e}")
                    log_journal({'event': 'loop_error', 'error': str(e)})
                    telegram_alert(f"❌ Loop error: {e}", 'WARN')

                # Sleep dengan interrupt check
                for _ in range(CFG['poll_interval_sec']):
                    if _shutdown_requested:
                        break
                    time.sleep(1)
        except KeyboardInterrupt:
            _shutdown_requested = True

        graceful_shutdown()
    else:
        p.error('Pilih: --test / --test-telegram / --scan / --once / --loop / '
                '--status / --pause / --resume / --close-all / --reset')


if __name__ == '__main__':
    main()
