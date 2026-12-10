"""
============================================================
BOT-TREE v5.1 — Classic Futures Grid Auto (Bitget-style)
============================================================
Alur utama:
  1. SCAN — hard filter (volume/spread/RWA) → soft filter (range 24h fee-safe)
  2. REZIM PASAR — mayoritas token bullish/bearish/sideway menentukan arah
     bot: long-only | short-only | netral (hedge).
  3. BUILD GRID klasik — range = HL/HH 24 jam, level equidistant, spacing > fee×safety,
     SEMUA level di sisi yang relevan dipasang (bukan hanya 3 terdekat).
  4. ORDER — limit entry + TP level tetangga (seperti grid futures Bitget).
  5. PENGAMAN — hanya: breakout range (pause/close), DD kill-switch, jarak likuidasi.

v5.1 (grid klasik): filter dipakai SEKALI saat membuat grid. Setelah itu grid
BEKU (range/jumlah grid tetap) dan terus berputar: level yang kena TP dipasang
ulang tanpa cek filter. Stop otomatis (gejolak, tren berbalik, regime, TP/SL
gabungan) default MATI — aktifkan lewat .env bila perlu. Qty per level dibagi
dari budget margin (MODAL × GRID_ALLOC_PCT × leverage / jumlah level).

Default modal: 20 USDT | leverage: 20x (override via .env MODAL / LEVERAGE)

Usage:
  python Bot-Tree.py --test
  python Bot-Tree.py --test-telegram
  python Bot-Tree.py --diagnose
  python Bot-Tree.py --replay BTCUSDT
  python Bot-Tree.py --backtest BTCUSDT
  python Bot-Tree.py --backtest ETHUSDT --bars 800
  python Bot-Tree.py --backtest BTCUSDT,ETHUSDT,SOLUSDT
  python Bot-Tree.py --backtest-multi --top 5
  python Bot-Tree.py --scan
  python Bot-Tree.py --scan-full
  python Bot-Tree.py --once --dry-run
  python Bot-Tree.py --once --demo
  python Bot-Tree.py --loop --demo
  python Bot-Tree.py --status
  python Bot-Tree.py --pause / --resume
  python Bot-Tree.py --close-all --demo
  python Bot-Tree.py --reset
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
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests

# ═══════════════════════════════════════════════════════════════
# LOAD .env (dengan strip inline comment)
# ═══════════════════════════════════════════════════════════════
_ENV = Path('.env')
if _ENV.exists():
    for _line in _ENV.read_text(encoding='utf-8').splitlines():
        _line = _line.strip()
        if not _line or _line.startswith('#') or '=' not in _line:
            continue
        _k, _v = _line.split('=', 1)
        _k = _k.strip()
        # FIX: strip inline comment ' #...'
        if ' #' in _v:
            _v = _v.split(' #', 1)[0]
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
    'mode': MODE,
    'base_url': 'https://api.bitget.com',
    'api_key': _K,
    'secret': _S,
    'passphrase': _P,
    'hold_mode_override': _env('HOLD_MODE', default='').lower(),

    'capital_usdt': _envf('MODAL', 20),
    'leverage': _envi('LEVERAGE', 20),
    'margin_mode': _env('MARGIN_MODE', default='isolated'),

    'maker_bps': _envf('MAKER_BPS', 2),
    'taker_bps': _envf('TAKER_BPS', 6),
    'slippage_bps': _envf('SLIPPAGE_BPS', 3),

    # Default v4: timeframe 15m (range grid lebih stabil vs 5m)
    'granularity': _env('GRANULARITY', default='15m'),
    'candle_limit': _envi('CANDLE_LIMIT', 800),
    'poll_interval_sec': _envi('POLL_INTERVAL', 60),
    'rescan_after_bars': _envi('RESCAN_AFTER_BARS', 4),

    'min_vol24_usdt': _envf('MIN_VOL24_USDT', 1000000),
    'max_spread_bps': _envf('MAX_SPREAD_BPS', 8),
    'min_atr_pct': _envf('MIN_ATR_PCT', 0.004),
    'max_atr_pct': _envf('MAX_ATR_PCT', 0.04),
    'scanner_only_mode': _envb('SCANNER_ONLY_MODE', False),
    'screener_max_symbols': _envi('SCREENER_MAX_SYMBOLS', 2),
    'hard_max_symbols': _envi('HARD_MAX_SYMBOLS', 2),
    'screener_blacklist': _env('SCREENER_BLACKLIST', default='').split(','),
    'penyaring_vol_min_usdt': _envf('PENYARING_VOL_MIN_USDT', 1000000),
    'penyaring_top_volume': _envi('PENYARING_TOP_VOLUME', 12),
    'exclude_rwa': _envb('EXCLUDE_RWA', True),
    'watchlist': _env('WATCHLIST', default='').split(','),

    'struct_pivot_w': _envi('STRUCT_PIVOT_W', 3),
    'ema_fast': _envi('EMA_FAST', 20),
    'ema_slow': _envi('EMA_SLOW', 50),
    'ema_macro': _envi('EMA_MACRO', 200),
    'atr_period': _envi('ATR_PERIOD', 14),
    'adx_period': _envi('ADX_PERIOD', 14),
    'adx_trend_min': _envf('ADX_TREND_MIN', 22),
    'adx_sideways_max': _envf('ADX_SIDEWAYS_MAX', 20),
    'rsi_period': _envi('RSI_PERIOD', 14),

    # Legacy near-price grid (pakai jika USE_RANGE_GRID=false)
    'grid_spacing_atr': _envf('GRID_SPACING_ATR', 1.5),
    'grid_max_levels': _envi('GRID_MAX_LEVELS', 5),
    'near_atr_mult': _envf('NEAR_ATR_MULT', 2.5),
    'range_min_atr': _envf('RANGE_MIN_ATR', 2.0),
    'qty_per_grid_pct': _envf('GRID_QTY_PCT', 0.05),   # legacy (SIZING_MODE=legacy)
    'max_inventory_pct': _envf('GRID_MAX_INV', 1.00),  # v5.1: 1.0 = semua level boleh terisi
    # v5.1 sizing: 'budget' = (MODAL×GRID_ALLOC_PCT×lev)/jumlah level | 'legacy'
    'sizing_mode': _env('SIZING_MODE', default='budget').lower(),

    # ── v4 classic range grid (15m) ──
    'use_range_grid': _envb('USE_RANGE_GRID', True),
    'range_buffer_atr': _envf('RANGE_BUFFER_ATR', 0.4),
    'min_range_atr_v4': _envf('MIN_RANGE_ATR_V4', 3.0),
    'min_spacing_atr': _envf('MIN_SPACING_ATR', 0.5),
    'fee_safety_mult': _envf('FEE_SAFETY_MULT', 2.0),
    'min_grids': _envi('MIN_GRIDS', 5),
    'max_grids': _envi('MAX_GRIDS', 10),
    # 0 / besar = pasang SEMUA level sisi yang relevan (grid klasik)
    'max_open_entries': _envi('MAX_OPEN_ENTRIES', 0),
    'range_entry_tol_atr': _envf('RANGE_ENTRY_TOL_ATR', 0.5),
    'breakout_buffer_atr': _envf('BREAKOUT_BUFFER_ATR', 0.5),
    'stale_atr_mult': _envf('STALE_ATR_MULT', 2.5),
    'hold_grid_on_rescan': _envb('HOLD_GRID_ON_RESCAN', True),
    # Breakout per-simbol: jangan auto-halt bot global
    'breakout_halt_bot': _envb('BREAKOUT_HALT_BOT', False),

    # ── v4.1 ──
    'stale_cancel_range_grid': _envb('STALE_CANCEL_RANGE_GRID', False),
    'grid_max_age_hours': _envf('GRID_MAX_AGE_HOURS', 24),
    'range_source': _env('RANGE_SOURCE', default='24h').lower(),   # 24h | swing
    'range_hours': _envf('RANGE_HOURS', 24),
    'max_range_atr': _envf('MAX_RANGE_ATR', 24),
    'max_range_pct': _envf('MAX_RANGE_PCT', 0.15),
    # v5.1: gerbang posisi harga dimatikan (1.0 / 0.0) — grid klasik boleh dibuat di mana saja
    'entry_pos_max_long': _envf('ENTRY_POS_MAX_LONG', 1.0),
    'entry_pos_min_short': _envf('ENTRY_POS_MIN_SHORT', 0.0),
    'neutral_pos_min': _envf('NEUTRAL_POS_MIN', 0.0),
    'neutral_pos_max': _envf('NEUTRAL_POS_MAX', 1.0),
    # filter tren kuat (veto)
    'adx_strong_min': _envf('ADX_STRONG_MIN', 20),
    'require_ema_stack': _envb('REQUIRE_EMA_STACK', False),
    'veto_ext_atr': _envf('VETO_EXT_ATR', 3.0),
    'veto_rsi_hi': _envf('VETO_RSI_HI', 75),
    'veto_rsi_lo': _envf('VETO_RSI_LO', 25),
    # rezim pasar (netral hanya jika semua pasar sideway)
    'regime_enabled': _envb('REGIME_ENABLED', True),
    'regime_breadth_min': _envf('REGIME_BREADTH_MIN', 0.55),
    'regime_btc_symbol': _env('REGIME_BTC_SYMBOL', default='BTCUSDT'),
    'regime_hysteresis_bars': _envi('REGIME_HYSTERESIS_BARS', 3),
    # gejolak / TP-SL gabungan
    'shock_atr_spike': _envf('SHOCK_ATR_SPIKE', 2.5),
    'shock_bar_mult': _envf('SHOCK_BAR_MULT', 4.0),
    'shock_cooldown_bars': _envi('SHOCK_COOLDOWN_BARS', 8),
    # v5.1: SEMUA stop otomatis default MATI (grid klasik tidak berhenti karena tren kecil)
    'stop_on_shock': _envb('STOP_ON_SHOCK', False),
    'stop_on_trend_reversal': _envb('STOP_ON_TREND_REVERSAL', False),
    'stop_on_regime': _envb('STOP_ON_REGIME', False),
    'grid_alloc_pct': _envf('GRID_ALLOC_PCT', 0.50),   # porsi MODAL untuk margin grid
    'grid_tp_pct': _envf('GRID_TP_PCT', 0.0),          # 0 = mati (TP gabungan)
    'grid_sl_pct': _envf('GRID_SL_PCT', 0.0),          # 0 = mati (SL gabungan)
    # Breakout range: 'pause' (seperti Bitget: stop order baru, posisi ditahan,
    # lanjut otomatis bila harga kembali ke range) | 'close' (tutup semua simbol itu)
    'breakout_action': _env('BREAKOUT_ACTION', default='pause').lower(),
    # True = leverage exchange diturunkan agar likuidasi di luar range (disarankan).
    # False = pakai LEVERAGE apa adanya (bisa sampai 100x di Bitget, risiko likuidasi tinggi)
    'lev_auto_clamp': _envb('LEV_AUTO_CLAMP', True),
    'liq_safety_mult': _envf('LIQ_SAFETY_MULT', 1.5),

    'sideways_enabled': _envb('SIDEWAYS_ENABLED', True),
    'sideways_lookback': _envi('SIDEWAYS_LOOKBACK', 96),
    'sideways_min_swings': _envi('SIDEWAYS_MIN_SWINGS', 2),
    'sideways_range_min_atr': _envf('SIDEWAYS_RANGE_MIN_ATR', 2.0),

    'extreme_body_atr': _envf('EXTREME_BODY_ATR', 3.0),
    'score_min': _envf('SCORE_MIN', 40),

    'atr_stop_mult': _envf('ATR_STOP_MULT', 2.5),
    'trail_atr_mult': _envf('TRAIL_ATR_MULT', 3.0),
    'trail_enabled': _envb('TRAIL_ENABLED', False),
    'risk_per_trade': _envf('RISK_PER_TRADE', 0.004),
    # Grid klasik: SL per-level OFF (breakout/stop grid yang menghentikan)
    'exchange_sl': _envb('EXCHANGE_SL', False),
    'exchange_tp': _envb('EXCHANGE_TP', True),
    'stop_cooldown_bars': _envi('STOP_COOLDOWN_BARS', 3),
    'tp_min_pct': _envf('TP_MIN_PCT', 0.002),
    'tp_slippage_tolerance_pct': _envf('TP_SLIPPAGE_TOLERANCE_PCT', 0.002),
    'sync_miss_limit': _envi('SYNC_MISS_LIMIT', 4),

    'emergency_single_bar_pct': _envf('EMERGENCY_SINGLE_BAR_PCT', 0.30),
    'emergency_use_adaptive': _envb('EMERGENCY_USE_ADAPTIVE', False),
    'emergency_atr_mult': _envf('EMERGENCY_ATR_MULT', 8),
    # v5.1: 1.5% (dulu 5% — bentrok dengan leverage tinggi, posisi langsung ditutup paksa)
    'emergency_near_liq_dist': _envf('EMERGENCY_NEAR_LIQ_DIST', 0.015),
    'emergency_halt_after': _envb('EMERGENCY_HALT_AFTER', False),
    # False = jangan close + halt karena pembalikan arah (demo / uji profit)
    'emergency_trend_flip': _envb('EMERGENCY_TREND_FLIP', False),

    'max_total_dd': _envf('MAX_DD', 0.15),
    'daily_dd_limit': _envf('DAILY_DD_LIMIT', 0.06),
    'max_total_exposure_pct': _envf('MAX_TOTAL_EXPOSURE_PCT', 1.0),
    'max_per_symbol_exposure_pct': _envf('MAX_PER_SYMBOL_EXPOSURE_PCT', 1.0),

    'circuit_threshold': _envi('CIRCUIT_THRESHOLD', 5),
    'circuit_cooldown_sec': _envf('CIRCUIT_COOLDOWN_SEC', 120),
    'rate_limit_per_sec': _envi('RATE_LIMIT_PER_SEC', 10),
    'rate_limit_per_min': _envi('RATE_LIMIT_PER_MIN', 200),

    'feed_stale_sec': _envf('FEED_STALE_SEC', 90),
    'stale_skip_order': _envb('STALE_SKIP_ORDER', True),
    'http_max_retries': _envi('HTTP_MAX_RETRIES', 4),
    'http_backoff_base_sec': _envf('HTTP_BACKOFF_BASE_SEC', 0.5),
    'http_backoff_max_sec': _envf('HTTP_BACKOFF_MAX_SEC', 16.0),

    'heartbeat_interval_sec': _envi('HEARTBEAT_INTERVAL_SEC', 1800),
    'daily_report_hour': _envi('DAILY_REPORT_HOUR', 23),
    'send_scan_telegram': _envb('SEND_SCAN_TELEGRAM', True),

    'startup_reconcile': _envb('STARTUP_RECONCILE', True),
    'auto_flatten_on_restart': _envb('AUTO_FLATTEN_ON_RESTART', False),
    'flatten_on_shutdown': _envb('FLATTEN_ON_SHUTDOWN', False),

    'journal_max_size_mb': _envi('JOURNAL_MAX_SIZE_MB', 10),

    'telegram_token': _env('TELEGRAM_TOKEN', default=''),
    'telegram_chat_id': _env('TELEGRAM_CHAT_ID', default=''),
}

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


def granularity_to_seconds(granularity):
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
# RATE LIMITER
# ═══════════════════════════════════════════════════════════════
class RateLimiter:
    def __init__(self, per_sec=20, per_min=300):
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
                time.sleep((1 - self.sec_tokens) / self.per_sec)
                self.sec_tokens = 1
            if self.min_tokens < 1:
                time.sleep((1 - self.min_tokens) * 60 / self.per_min)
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
    if not (CFG['telegram_token'] and CFG['telegram_chat_id']):
        print("❌ TELEGRAM_TOKEN atau TELEGRAM_CHAT_ID kosong di .env")
        return False
    try:
        r = requests.get(f"https://api.telegram.org/bot{CFG['telegram_token']}/getMe", timeout=10)
        data = r.json()
        if not data.get('ok'):
            print(f"❌ Token invalid: {data.get('description', '?')}")
            return False
        print(f"✅ Bot: @{data['result'].get('username', '?')}")

        msg = (f"🤖 Bot-Tree v5.0 Classic Grid test\n"
               f"Waktu: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
               f"Mode: {CFG['mode']}")
        r2 = requests.post(f"https://api.telegram.org/bot{CFG['telegram_token']}/sendMessage",
                           json={'chat_id': CFG['telegram_chat_id'], 'text': msg}, timeout=10)
        if not r2.json().get('ok'):
            print(f"❌ Chat ID invalid: {r2.json().get('description', '?')}")
            return False
        print("✅ Pesan test terkirim ke Telegram")
        return True
    except Exception as e:
        print(f"❌ Error: {e}")
        return False


# ═══════════════════════════════════════════════════════════════
# HELPERS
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
# BITGET CLIENT — dengan time sync (patch #2)
# ═══════════════════════════════════════════════════════════════
class BitgetClient:
    def __init__(self, cfg):
        self.cfg = cfg
        self.demo = cfg['mode'] == 'demo'
        self.session = requests.Session()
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
        self._time_offset_ms = 0
        self._time_offset_ts = 0.0
        self._last_request_time = 0.0

    def _get_server_offset_ms(self, force=False):
        """Cache offset ke server. Refresh tiap 5 menit (atau force)."""
        if (not force and self._time_offset_ts > 0
                and time.time() - self._time_offset_ts < 300):
            return self._time_offset_ms
        # Try /api/v3/public/time
        try:
            r = self.session.get(self.cfg['base_url'] + '/api/v3/public/time', timeout=5)
            data = r.json()
            server_ms = int((data.get('data') or {}).get('serverTime', 0))
            if server_ms > 0:
                self._time_offset_ms = server_ms - int(time.time() * 1000)
                self._time_offset_ts = time.time()
                if abs(self._time_offset_ms) > 5000:
                    print(f"    ⚠ Server offset {self._time_offset_ms:+d} ms (>5s) — sync NTP")
                return self._time_offset_ms
        except Exception:
            pass
        # Fallback: Date header
        try:
            r = self.session.head(self.cfg['base_url'], timeout=5)
            date_str = r.headers.get('Date', '')
            if date_str:
                server_dt = parsedate_to_datetime(date_str)
                server_ms = int(server_dt.timestamp() * 1000)
                self._time_offset_ms = server_ms - int(time.time() * 1000)
                self._time_offset_ts = time.time()
                return self._time_offset_ms
        except Exception:
            pass
        return self._time_offset_ms

    def _sign(self, ts, method, path, query='', body=''):
        msg = ts + method.upper() + path + ('?' + query if query else '') + body
        mac = hmac.new(self.cfg['secret'].encode(), msg.encode(), hashlib.sha256)
        return base64.b64encode(mac.digest()).decode()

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
        log_journal({'event': 'circuit_open', 'reason': reason})
        telegram_alert(f"🚨 Circuit breaker: {reason}", 'CRIT')

    def circuit_is_open(self):
        return time.time() < self.circuit_open_until

    def circuit_remaining(self):
        return max(0.0, self.circuit_open_until - time.time())

    def _request(self, method, path, params=None, body=None, retryable=True):
        if self.circuit_is_open():
            raise RuntimeError(f"Circuit open ({self.circuit_remaining():.0f}s)")

        # Force time re-sync after long idle (device sleep / long pause)
        now = time.time()
        if self._last_request_time > 0 and (now - self._last_request_time) > 120:
            self._get_server_offset_ms(force=True)
        self._last_request_time = now

        self.rate_limiter.acquire()
        query = '&'.join(f'{k}={v}' for k, v in (params or {}).items())
        body_str = json.dumps(body, separators=(',', ':')) if body else ''
        url = self.cfg['base_url'] + path + ('?' + query if query else '')
        max_retries = self.cfg['http_max_retries'] if retryable else 0
        last_exc = None

        for attempt in range(max_retries + 1):
            # FIX: pakai server offset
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
                    self._open_circuit(f'HTTP {r.status_code}')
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
                        self._open_circuit(f'API {code}')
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
        if force or self._hold_mode is None or time.time() - self._hold_checked_at > 600:
            try:
                settings = self.get_settings()
                hm = str(settings.get('holdMode') or settings.get('posMode') or '').lower()
                if hm:
                    self._hold_mode = hm
                elif self._hold_mode is None:
                    try:
                        positions = self.get_positions()
                        for p in positions:
                            if p.get('posSide') in ('long', 'short'):
                                self._hold_mode = 'hedge_mode'
                                break
                    except Exception:
                        pass
                if self._hold_mode is None:
                    self._hold_mode = 'one_way_mode'
                self._hold_checked_at = time.time()
            except Exception as e:
                if self._hold_mode is None:
                    print(f"    ⚠ hold mode gagal ({e}) — one-way")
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
        return False if hm is None else ('hedge' in hm)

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
        # Bitget UTA: limit max 100 (error 40020 if >100)
        lim = max(1, min(int(limit or 50), 100))
        params = {'category': 'USDT-FUTURES', 'limit': str(lim)}
        if symbol:
            params['symbol'] = symbol
        return _as_list(self._request('GET', '/api/v3/trade/history-orders', params))

    def get_fills(self, symbol=None, limit=100, order_id=None):
        """GET /api/v3/trade/fills — Bitget sumber kebenaran untuk PnL."""
        lim = max(1, min(int(limit or 100), 100))
        params = {'category': 'USDT-FUTURES', 'limit': str(lim)}
        if symbol:
            params['symbol'] = symbol
        if order_id:
            params['orderId'] = order_id
        return _as_list(self._request('GET', '/api/v3/trade/fills', params))

    def set_leverage(self, symbol, leverage):
        return self._request('POST', '/api/v3/account/set-leverage', body={
            'category': 'USDT-FUTURES', 'symbol': symbol, 'leverage': str(leverage),
        })

    # PATCH #3: set_margin_mode dihapus — endpoint tidak ada di UTA v3

    # ── Orders ──
    def place_order(self, symbol, side, pos_side, order_type, qty,
                    price=None, tif='gtc', reduce_only=False, client_oid=None,
                    stop_loss=None, take_profit=None):
        body = {
            'category': 'USDT-FUTURES', 'symbol': symbol,
            'qty': fmt_num(qty), 'side': side,
            'orderType': order_type,
        }
        if order_type == 'limit':
            body['timeInForce'] = tif
        # Hedge: always send posSide; reduceOnly only for one-way
        # One-way: never send posSide; reduceOnly when requested
        if self.is_hedge():
            if pos_side:
                body['posSide'] = pos_side
            # Di hedge mode jangan kirim reduceOnly bersama posSide (error 25238)
            if reduce_only and not pos_side:
                body['reduceOnly'] = 'yes'
        else:
            if reduce_only:
                body['reduceOnly'] = 'yes'
            else:
                body['reduceOnly'] = 'no'
        if price is not None:
            body['price'] = fmt_num(price)
        if client_oid:
            body['clientOid'] = client_oid
        if stop_loss and self.sl_supported and not reduce_only:
            body['stopLoss'] = fmt_num(stop_loss)
        if take_profit and self.tp_supported and not reduce_only:
            body['takeProfit'] = fmt_num(take_profit)

        try:
            return self._request('POST', '/api/v3/trade/place-order', body=body, retryable=False)
        except RuntimeError as e:
            e_str = str(e)
            if not e_str.startswith('API '):
                raise
            if '25238' in e_str and reduce_only:
                # Fallback: toggle posSide/reduceOnly
                body_retry = dict(body)
                if self.is_hedge():
                    body_retry.pop('posSide', None)
                    body_retry['reduceOnly'] = 'yes'
                else:
                    body_retry.pop('reduceOnly', None)
                    if pos_side:
                        body_retry['posSide'] = pos_side
                print(f"    ⚠ 25238 — fallback order format {symbol}")
                try:
                    return self._request('POST', '/api/v3/trade/place-order', body=body_retry, retryable=False)
                except RuntimeError as e2:
                    print(f"    🚨 25238 fallback gagal {symbol}: {e2}")
                    telegram_alert(f"🚨 25238 {symbol}: {e2}", "CRIT")
                    raise e2
            if 'stopLoss' in body:
                body_sl = {k: v for k, v in body.items() if k != 'stopLoss'}
                try:
                    res = self._request('POST', '/api/v3/trade/place-order', body=body_sl, retryable=False)
                    self.sl_supported = False
                    print("    ⚠ SL inline ditolak — fallback plan-order")
                    return res
                except RuntimeError:
                    pass
            if 'takeProfit' in body:
                body_tp = {k: v for k, v in body.items() if k != 'takeProfit'}
                try:
                    res = self._request('POST', '/api/v3/trade/place-order', body=body_tp, retryable=False)
                    self.tp_supported = False
                    print("    ⚠ TP inline ditolak — fallback plan-order")
                    return res
                except RuntimeError:
                    pass
            raise

    def place_plan_order(self, symbol, side, pos_side, plan_type, trigger_price,
                         qty, execute_price=None, reduce_only=True):
        body = {
            'category': 'USDT-FUTURES', 'symbol': symbol,
            'planType': plan_type, 'triggerPrice': fmt_num(trigger_price),
            'triggerType': 'mark_price', 'side': side, 'size': fmt_num(qty),
        }
        # Hedge: posSide saja (plan pos_loss/pos_profit implicit reduce).
        # One-way: reduceOnly, tanpa posSide.
        if self.is_hedge():
            if pos_side:
                body['posSide'] = pos_side
        else:
            body['reduceOnly'] = 'yes' if reduce_only else 'no'
        if execute_price:
            body['executePrice'] = fmt_num(execute_price)
        try:
            return self._request('POST', '/api/v3/trade/place-plan-order', body=body, retryable=False)
        except RuntimeError as e:
            err = str(e)
            if '25238' in err or 'posSide' in err.lower() or 'reduceOnly' in err.lower():
                body_fb = dict(body)
                if self.is_hedge():
                    body_fb.pop('posSide', None)
                    body_fb['reduceOnly'] = 'yes'
                else:
                    body_fb.pop('reduceOnly', None)
                    if pos_side:
                        body_fb['posSide'] = pos_side
                print(f"    ⚠ plan-order 25238 — fallback format {symbol}")
                try:
                    return self._request('POST', '/api/v3/trade/place-plan-order', body=body_fb, retryable=False)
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
        """Close position with correct params for hedge vs one-way.
        Hedge : side + posSide (NO reduceOnly)
        One-way: side + reduceOnly=yes (NO posSide)
        Fallback on 25238 to the alternate format.
        """
        qty = 0.0
        for p in self.get_positions(symbol):
            if p.get('symbol') != symbol or pos_side_of(p) != pos_side:
                continue
            qty = pos_qty_of(p)
            break
        if qty <= 0:
            return None
        side = 'sell' if pos_side == 'long' else 'buy'
        hedge = self.is_hedge()

        def _try(body):
            return self._request('POST', '/api/v3/trade/place-order', body=body, retryable=False)

        # Primary format by mode
        if hedge:
            body = {
                'category': 'USDT-FUTURES', 'symbol': symbol,
                'qty': fmt_num(qty), 'side': side, 'posSide': pos_side,
                'orderType': 'market',
            }
        else:
            body = {
                'category': 'USDT-FUTURES', 'symbol': symbol,
                'qty': fmt_num(qty), 'side': side,
                'orderType': 'market', 'reduceOnly': 'yes',
            }

        try:
            return _try(body)
        except RuntimeError as e:
            err = str(e)
            if '25238' not in err and 'posSide' not in err.lower() and 'reduceOnly' not in err.lower():
                raise
            # Fallback: swap format
            print(f"    ⚠ close {pos_side} 25238 — fallback format")
            if hedge:
                body_fb = {
                    'category': 'USDT-FUTURES', 'symbol': symbol,
                    'qty': fmt_num(qty), 'side': side,
                    'orderType': 'market', 'reduceOnly': 'yes',
                }
            else:
                body_fb = {
                    'category': 'USDT-FUTURES', 'symbol': symbol,
                    'qty': fmt_num(qty), 'side': side, 'posSide': pos_side,
                    'orderType': 'market',
                }
            try:
                return _try(body_fb)
            except RuntimeError as e2:
                print(f"    🚨 close {symbol} {pos_side} gagal total: {e2}")
                telegram_alert(f"🚨 close failed {symbol} {pos_side}: {e2}", "CRIT")
                raise e2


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


def range_24h(candles):
    """HL/HH dari N jam terakhir (default 24 jam) sesuai timeframe."""
    bars = max(10, int(CFG['range_hours'] * 3600 // max(1, granularity_to_seconds(CFG['granularity']))))
    seg = candles[-min(len(candles), bars):]
    return min(x['l'] for x in seg), max(x['h'] for x in seg)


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


def build_range_grid(arah, harga, hl, hh, atr_v, fee_bps=None, cfg=None):
    """Classic futures range grid — aturan build v4:

    1) arah: +1 long (bullish) | -1 short (bearish) | 0 netral (hanya sideways)
    2) range_low/high = swing bounds + buffer ATR; tolak jika lebar < min_range_atr*ATR
       atau spacing/level < fee×safety
    3) n_grids = f(width, atr, fee) clamp [min_grids, max_grids]
    4) levels = linspace(range_low, range_high, n_grids+1)
    5) Long : buy di level ≤ harga (di dalam kotak); TP = level di atasnya
       Short: sell di level ≥ harga; TP = level di bawahnya
       Netral: buy < mid, sell > mid (butuh hedge), hanya jika arah==0
    """
    cfg = cfg or CFG
    if atr_v <= 0 or harga <= 0 or hh is None or hl is None or hh <= hl:
        return {'ok': False, 'reason': 'invalid_input'}

    fee_bps = fee_bps if fee_bps is not None else (
        cfg.get('maker_bps', 2) + cfg.get('taker_bps', 6) + 2 * cfg.get('slippage_bps', 3)
    )

    # --- 2) rentang fixed + buffer ---
    buffer = float(cfg.get('range_buffer_atr', 0.3)) * atr_v
    range_low = float(hl) - buffer
    range_high = float(hh) + buffer
    if range_high <= range_low:
        return {'ok': False, 'reason': 'invalid_range'}

    width = range_high - range_low
    width_atr = width / atr_v
    min_width_atr = float(cfg.get('min_range_atr_v4', 4.0))
    if width_atr < min_width_atr:
        return {
            'ok': False, 'reason': 'range_too_narrow',
            'range_low': range_low, 'range_high': range_high,
            'width_atr': width_atr, 'min_width_atr': min_width_atr,
        }

    max_w_atr = float(cfg.get('max_range_atr') or 0)
    if max_w_atr > 0 and width_atr > max_w_atr:
        return {'ok': False, 'reason': 'range_too_wide',
                'range_low': range_low, 'range_high': range_high,
                'width_atr': width_atr, 'max_width_atr': max_w_atr}
    width_pct = width / harga
    max_w_pct = float(cfg.get('max_range_pct') or 0)
    if max_w_pct > 0 and width_pct > max_w_pct:
        return {'ok': False, 'reason': 'range_too_wide_pct',
                'range_low': range_low, 'range_high': range_high,
                'width_pct': width_pct, 'max_width_pct': max_w_pct}

    edge_tol = float(cfg.get('range_entry_tol_atr', 0.5)) * atr_v
    if harga < range_low - edge_tol or harga > range_high + edge_tol:
        return {
            'ok': False, 'reason': 'price_outside_range',
            'range_low': range_low, 'range_high': range_high, 'harga': harga,
        }

    # posisi harga di dalam range (0=bawah, 1=atas)
    pos = (harga - range_low) / width
    if arah > 0 and pos > float(cfg.get('entry_pos_max_long', 0.70)):
        return {'ok': False, 'reason': 'price_near_top', 'pos': pos,
                'range_low': range_low, 'range_high': range_high}
    if arah < 0 and pos < float(cfg.get('entry_pos_min_short', 0.30)):
        return {'ok': False, 'reason': 'price_near_bottom', 'pos': pos,
                'range_low': range_low, 'range_high': range_high}
    if arah == 0 and not (float(cfg.get('neutral_pos_min', 0.30)) <= pos
                          <= float(cfg.get('neutral_pos_max', 0.70))):
        return {'ok': False, 'reason': 'price_not_mid', 'pos': pos,
                'range_low': range_low, 'range_high': range_high}

    # --- profit/level harus > fee × safety ---
    min_spacing_fee = harga * (fee_bps / 10_000.0) * float(cfg.get('fee_safety_mult', 2.0))
    min_spacing_atr = float(cfg.get('min_spacing_atr', 0.8)) * atr_v
    min_spacing = max(min_spacing_fee, min_spacing_atr)

    # --- 3) n_grids dari lebar & fee, clamp ---
    min_grids = max(2, int(cfg.get('min_grids', 4)))
    max_grids = max(min_grids, int(cfg.get('max_grids', 8)))
    n_ideal = max(1, int(width // min_spacing)) if min_spacing > 0 else min_grids
    n_grids = max(min_grids, min(max_grids, n_ideal))
    spacing = width / n_grids
    if spacing < min_spacing * 0.95:
        n_try = int(width // min_spacing) if min_spacing > 0 else min_grids
        n_grids = max(min_grids, min(max_grids, max(1, n_try)))
        spacing = width / n_grids
        if spacing < min_spacing * 0.95:
            return {
                'ok': False, 'reason': 'spacing_not_fee_safe',
                'spacing': spacing, 'min_spacing': min_spacing,
                'range_low': range_low, 'range_high': range_high,
            }

    # --- 4) linspace levels ---
    levels = [range_low + i * spacing for i in range(n_grids + 1)]
    uniq = []
    for px in levels:
        if not uniq or abs(px - uniq[-1]) > spacing * 0.05:
            uniq.append(px)
    levels = uniq
    if len(levels) < min_grids + 1:
        return {
            'ok': False, 'reason': 'too_few_levels',
            'n_levels': len(levels),
            'range_low': range_low, 'range_high': range_high,
        }

    mid = (range_low + range_high) / 2.0
    # max_open_entries <= 0 → pasang SEMUA level (grid klasik Bitget-style)
    _moe = int(cfg.get('max_open_entries', 0) or 0)
    max_open = None if _moe <= 0 else max(1, _moe)
    buy_levels, sell_levels = [], []

    # --- 5) pilih sisi entry (classic: semua level di sisi aktif) ---
    if arah > 0:
        # Long: buy di SEMUA level ≤ harga di dalam kotak
        buy_levels = sorted(
            [px for px in levels if range_low <= px <= harga],
            reverse=True,
        )
        if max_open is not None:
            buy_levels = buy_levels[:max_open]
    elif arah < 0:
        # Short: sell di SEMUA level ≥ harga
        sell_levels = sorted(
            [px for px in levels if harga <= px <= range_high],
        )
        if max_open is not None:
            sell_levels = sell_levels[:max_open]
    else:
        # Netral: buy di bawah mid, sell di atas mid
        buy_levels = sorted(
            [px for px in levels if range_low <= px < mid and px <= harga],
            reverse=True,
        )
        sell_levels = sorted(
            [px for px in levels if mid < px <= range_high and px >= harga],
        )
        if max_open is not None:
            buy_levels = buy_levels[:max_open]
            sell_levels = sell_levels[:max_open]

    if not buy_levels and not sell_levels:
        return {
            'ok': False, 'reason': 'no_placeable_levels',
            'range_low': range_low, 'range_high': range_high, 'harga': harga, 'mid': mid,
        }

    # TP = level tetangga di ladder (1 grid di atas/bawah), bukan ±ATR
    def tp_long(entry_px):
        for px in levels:
            if px > entry_px + spacing * 0.25:
                return px
        return min(entry_px + spacing, range_high)

    def tp_short(entry_px):
        for px in reversed(levels):
            if px < entry_px - spacing * 0.25:
                return px
        return max(entry_px - spacing, range_low)

    # Pastikan TP memberi profit kotor ≥ min_spacing_fee (setelah fee×safety)
    buy_plan, sell_plan = [], []
    for px in buy_levels:
        tp = tp_long(px)
        if tp - px < min_spacing_fee * 0.9:
            continue  # skip level yang TP-nya terlalu dekat setelah snap/noise
        buy_plan.append((px, tp))
    for px in sell_levels:
        tp = tp_short(px)
        if px - tp < min_spacing_fee * 0.9:
            continue
        sell_plan.append((px, tp))

    if not buy_plan and not sell_plan:
        return {
            'ok': False, 'reason': 'tp_not_fee_safe',
            'range_low': range_low, 'range_high': range_high,
            'spacing': spacing, 'min_spacing_fee': min_spacing_fee,
        }

    mode = 'tren' if arah != 0 else 'netral'
    mode_label = 'long' if arah > 0 else ('short' if arah < 0 else 'netral')

    return {
        'ok': True,
        'reason': 'ok',
        'mode': mode,
        'mode_label': mode_label,
        'arah': arah,
        'range_low': range_low,
        'range_high': range_high,
        'mid': mid,
        'spacing': spacing,
        'n_grids': n_grids,
        'levels': levels,
        'buy_levels': [p[0] for p in buy_plan],
        'sell_levels': [p[0] for p in sell_plan],
        'buy_plan': buy_plan,
        'sell_plan': sell_plan,
        'atr': atr_v,
        'width_atr': width_atr,
        'width_pct': width_pct,
        'pos': pos,
        'range_cost_ratio': (width / min_spacing) if min_spacing > 0 else 0.0,
        'status': 'active',
        'meta': {
            'min_spacing': min_spacing,
            'min_spacing_fee': min_spacing_fee,
            'min_spacing_atr': min_spacing_atr,
            'fee_bps': fee_bps,
            'buffer': buffer,
            'n_ideal': n_ideal,
        },
    }


def is_range_breakout(harga, grid, atr_v=None, cfg=None):
    """Harga keluar kotak grid → break_down / break_up / None.

    Fitur 5: exit PER SIMBOL saja (bukan sweep massal semua pair).
    """
    cfg = cfg or CFG
    if not grid or harga <= 0:
        return None
    lo = grid.get('range_low')
    hi = grid.get('range_high')
    if lo is None or hi is None:
        return None
    atr = atr_v if atr_v and atr_v > 0 else (grid.get('atr') or 0.0)
    buf = cfg.get('breakout_buffer_atr', 0.5) * atr if atr > 0 else 0.0
    if harga < lo - buf:
        return 'break_down'
    if harga > hi + buf:
        return 'break_up'
    return None


def log_grid_decision(symbol, analysis, plan, extra=None):
    """Logging parameter penuh (fitur 1) — setiap keputusan grid transparan."""
    plan = plan or {}
    meta = plan.get('meta') or {}
    msg = (
        f"    📋 GRID-DECISION {symbol} | arah={plan.get('mode_label') or analysis.get('mode')} "
        f"| label={analysis.get('label')} adx={analysis.get('adx', 0):.1f} "
        f"skor={analysis.get('skor')} | "
        f"range={plan.get('range_low')}..{plan.get('range_high')} "
        f"({plan.get('width_atr', 0):.2f} ATR) | "
        f"grids={plan.get('n_grids')} spacing={plan.get('spacing')} | "
        f"buys={len(plan.get('buy_plan') or [])} sells={len(plan.get('sell_plan') or [])} | "
        f"fee_bps={meta.get('fee_bps')} min_sp={meta.get('min_spacing')} | "
        f"reason={plan.get('reason', analysis.get('range_reject') or analysis.get('alasan_tren'))}"
    )
    print(msg)
    payload = {
        'event': 'grid_decision',
        'symbol': symbol,
        'mode': plan.get('mode') or analysis.get('mode'),
        'mode_label': plan.get('mode_label'),
        'label': analysis.get('label'),
        'adx': analysis.get('adx'),
        'skor': analysis.get('skor'),
        'harga': analysis.get('harga'),
        'atr': analysis.get('atr'),
        'range_low': plan.get('range_low'),
        'range_high': plan.get('range_high'),
        'mid': plan.get('mid'),
        'spacing': plan.get('spacing'),
        'n_grids': plan.get('n_grids'),
        'width_atr': plan.get('width_atr'),
        'buy_plan': plan.get('buy_plan'),
        'sell_plan': plan.get('sell_plan'),
        'meta': meta,
        'reason': plan.get('reason') or analysis.get('range_reject') or analysis.get('alasan_tren'),
        'layak': analysis.get('layak'),
    }
    if extra:
        payload.update(extra)
    log_journal(payload)



# ═══════════════════════════════════════════════════════════════
# v4.1 — FILTER TREN, REZIM PASAR, GEJOLAK, TP/SL GABUNGAN
# ═══════════════════════════════════════════════════════════════
MARKET_REGIME = {
    'sideways': False, 'streak': 0, 'last_bar_ts': None,
    'breadth': None, 'btc': {}, 'active_gate': False,
    # v5: arah mayoritas pasar → force arah grid global
    # 'long' | 'short' | 'netral' | None
    'direction': None,
    'bull_pct': 0.0, 'bear_pct': 0.0, 'side_pct': 0.0,
    'n_scored': 0,
}


def netral_allowed():
    """Netral (hedge) hanya boleh jika pasar sideway (setelah histeresis)."""
    if not CFG.get('regime_enabled', True) or not MARKET_REGIME.get('active_gate'):
        return True
    return bool(MARKET_REGIME.get('sideways')) or MARKET_REGIME.get('direction') == 'netral'


def market_direction():
    """Arah global bot dari mayoritas pasar: 'long' | 'short' | 'netral' | None."""
    if not CFG.get('regime_enabled', True):
        return None
    return MARKET_REGIME.get('direction')


def _tr_list(candles):
    out, pc = [], None
    for x in candles:
        rng = x['h'] - x['l']
        out.append(rng if pc is None else max(rng, abs(x['h'] - pc), abs(x['l'] - pc)))
        pc = x['c']
    return out


def vol_shock(candles, cfg=None):
    """Lonjakan volatilitas / candle ekstrem → alasan (str) atau None."""
    cfg = cfg or CFG
    if len(candles) < 60:
        return None
    tr = _tr_list(candles)
    base = sorted(tr[-100:-4])
    med = base[len(base) // 2]
    if med <= 0:
        return None
    recent = sum(tr[-3:]) / 3.0
    if recent >= cfg['shock_atr_spike'] * med:
        return f"ATR melonjak {recent / med:.1f}x median"
    if tr[-1] >= cfg['shock_bar_mult'] * med:
        return f"candle ekstrem {tr[-1] / med:.1f}x median"
    return None


def trend_veto(candles, arah, harga, atr_v, adx_v, rsi_v=None):
    """Gerbang teknikal: daftar alasan veto (kosong = lolos)."""
    veto = []
    if arah == 0 or atr_v <= 0:
        return veto
    cl = [x['c'] for x in candles]
    e_f = ema_series(cl, CFG['ema_fast'])
    e_s = ema_series(cl, CFG['ema_slow'])
    if adx_v < CFG['adx_strong_min']:
        veto.append(f"ADX {adx_v:.1f} < {CFG['adx_strong_min']:g}")
    if CFG.get('require_ema_stack', True):
        if len(cl) >= CFG['ema_macro'] + 5:
            e_m = ema_series(cl, CFG['ema_macro'])
            ok = (e_f[-1] > e_s[-1] > e_m[-1]) if arah > 0 else (e_f[-1] < e_s[-1] < e_m[-1])
            if not ok:
                veto.append('EMA 20/50/200 tidak berurutan')
        k = 10
        if len(e_s) > k:
            slope_ok = (e_s[-1] > e_s[-1 - k]) if arah > 0 else (e_s[-1] < e_s[-1 - k])
            if not slope_ok:
                veto.append('kemiringan EMA50 berlawanan')
    ext = abs(harga - e_f[-1]) / atr_v
    if ext > CFG['veto_ext_atr']:
        veto.append(f"ekstensi {ext:.1f} ATR dari EMA{CFG['ema_fast']}")
    if rsi_v is not None:
        if arah > 0 and rsi_v > CFG['veto_rsi_hi']:
            veto.append(f"RSI {rsi_v:.0f} jenuh beli")
        if arah < 0 and rsi_v < CFG['veto_rsi_lo']:
            veto.append(f"RSI {rsi_v:.0f} jenuh jual")
    shock = vol_shock(candles)
    if shock:
        veto.append(shock)
    return veto


def btc_sideways_check(client):
    """Jangkar BTC: ADX rendah, tanpa breakout 24 jam, ATR tidak melonjak."""
    sym = CFG['regime_btc_symbol']
    raw = client.get_candles(sym, limit=CFG['candle_limit'])
    candles = parse_candles(raw)
    if len(candles) < 100:
        return False, {'alasan': 'data BTC kurang'}, None
    adx_v = adx_value(candles, CFG['adx_period'])
    atr_v = atr_value(candles, CFG['atr_period'])
    lo, hi = range_24h(candles[:-1])
    px = candles[-1]['c']
    buf = 0.3 * atr_v
    breakout = px < lo - buf or px > hi + buf
    shock = vol_shock(candles)
    ok = adx_v < CFG['adx_sideways_max'] and not breakout and not shock
    info = {'adx': round(adx_v, 1), 'breakout': breakout, 'shock': shock}
    return ok, info, candles[-1]['t']


def update_market_regime(client, breadth=None, counts=None):
    """Update rezim pasar + arah mayoritas (v5).

    counts: optional dict {'bull': n, 'bear': n, 'side': n} dari soft-filter kandidat.
    Arah:
      - sideway (BTC + breadth) → netral
      - mayoritas bull → long
      - mayoritas bear → short
      - seimbang → netral
    """
    R = MARKET_REGIME
    R['active_gate'] = True
    try:
        ok_btc, info, bar_ts = btc_sideways_check(client)
    except Exception as e:
        print(f"    ⚠ regime BTC gagal ({e}) — dianggap tidak sideway")
        ok_btc, info, bar_ts = False, {'alasan': str(e)[:40]}, None
    if breadth is not None:
        R['breadth'] = breadth
    br = R.get('breadth')
    breadth_ok = (br is not None) and br >= CFG['regime_breadth_min']
    raw_ok = ok_btc and breadth_ok
    if raw_ok:
        if bar_ts is None or bar_ts != R.get('last_bar_ts'):
            R['streak'] += 1
            R['last_bar_ts'] = bar_ts
        if R['streak'] >= CFG['regime_hysteresis_bars']:
            R['sideways'] = True
    else:
        R['streak'] = 0
        R['sideways'] = False
    R['btc'] = info

    # --- arah mayoritas dari counts kandidat ---
    if counts:
        n_b = int(counts.get('bull', 0) or 0)
        n_r = int(counts.get('bear', 0) or 0)
        n_s = int(counts.get('side', 0) or 0)
        n_tot = n_b + n_r + n_s
        R['n_scored'] = n_tot
        R['bull_pct'] = (n_b / n_tot) if n_tot else 0.0
        R['bear_pct'] = (n_r / n_tot) if n_tot else 0.0
        R['side_pct'] = (n_s / n_tot) if n_tot else 0.0
        if R['sideways'] or (n_tot > 0 and R['side_pct'] >= 0.50):
            R['direction'] = 'netral'
        elif n_b > n_r and R['bull_pct'] >= 0.40:
            R['direction'] = 'long'
        elif n_r > n_b and R['bear_pct'] >= 0.40:
            R['direction'] = 'short'
        else:
            R['direction'] = 'netral'
    elif R.get('direction') is None:
        R['direction'] = 'netral' if R['sideways'] else None

    dir_lbl = R.get('direction') or '?'
    print(f"    🌐 REGIME arah={dir_lbl.upper()} sideway={R['sideways']} "
          f"streak={R['streak']}/{CFG['regime_hysteresis_bars']} "
          f"btc_ok={ok_btc} {info} "
          f"breadth={'-' if br is None else f'{br:.0%}'} "
          f"| bull={R.get('bull_pct', 0):.0%} bear={R.get('bear_pct', 0):.0%} "
          f"side={R.get('side_pct', 0):.0%} (n={R.get('n_scored', 0)})")
    return R['sideways']


def safe_exchange_leverage(plan, harga, atr_v, cfg):
    """Leverage exchange: harga likuidasi harus di luar batas SL/breakout range."""
    lev = int(cfg['leverage'])
    if not plan or harga <= 0 or not cfg.get('lev_auto_clamp', True):
        return lev
    lo, hi = plan['range_low'], plan['range_high']
    buf = cfg.get('breakout_buffer_atr', 0.5) * atr_v
    dist = max(harga - (lo - buf), (hi + buf) - harga) / harga
    lev_max = int(1.0 / (dist * cfg.get('liq_safety_mult', 1.5) + 0.005))
    return max(1, min(lev, lev_max))


def check_grid_stop(client, symbol, sym_state, grid, analysis, candles, cfg):
    """Alasan berhenti (str) atau None. Dipanggil tiap step untuk grid aktif."""
    if cfg.get('stop_on_shock', False):
        shock = vol_shock(candles, cfg)
        if shock:
            return f"gejolak: {shock}"

    if cfg.get('stop_on_trend_reversal', False) and grid.get('mode') == 'tren':
        a0 = sym_state.get('analysis_arah') or 0
        if a0 != 0 and analysis.get('arah') == -a0:
            return 'tren berbalik terhadap grid'

    if (cfg.get('stop_on_regime', False) and grid.get('mode') == 'netral'
            and cfg.get('regime_enabled', True)):
        if not MARKET_REGIME.get('sideways'):
            return 'pasar tidak lagi sideway'

    # TP/SL gabungan (opsional; 0 = mati) = realized grid + unrealized posisi simbol
    alloc = cfg['capital_usdt'] * cfg['grid_alloc_pct'] * (2 if grid.get('mode') == 'netral' else 1)
    if alloc > 0 and (cfg.get('grid_tp_pct', 0) > 0 or cfg.get('grid_sl_pct', 0) > 0):
        pnl = float(grid.get('total_pnl') or 0.0)
        if grid_has_inventory(grid) or sym_state.get('has_position'):
            try:
                pnl += sum(_f(p.get('unrealisedPnl')) for p in client.get_positions(symbol)
                           if pos_qty_of(p) > 0)
            except Exception:
                pass
        frac = pnl / alloc
        if cfg.get('grid_tp_pct', 0) > 0 and frac >= cfg['grid_tp_pct']:
            return f"TP gabungan {frac:.2%} (pnl ${pnl:+.3f})"
        if cfg.get('grid_sl_pct', 0) > 0 and frac <= -cfg['grid_sl_pct']:
            return f"SL gabungan {frac:.2%} (pnl ${pnl:+.3f})"
    return None


def stop_grid(client, state, symbol, dry_run, reason, cooldown_bars=None):
    cd = cooldown_bars if cooldown_bars is not None else CFG['shock_cooldown_bars']
    print(f"    🛑 STOP GRID {symbol}: {reason}")
    close_symbol_all(client, symbol, dry_run)
    reset_symbol_state(state, symbol, cooldown_bars=cd)
    log_journal({'event': 'grid_stop', 'symbol': symbol, 'reason': reason,
                 'dry_run': dry_run})
    telegram_alert(f"🛑 STOP GRID {symbol}\n{reason}", 'WARN')


def grid_budget_notional(cfg, lev=None):
    """Total notional grid = MODAL × GRID_ALLOC_PCT × leverage efektif."""
    lev = float(lev or cfg['leverage'])
    return cfg['capital_usdt'] * cfg.get('grid_alloc_pct', 0.5) * lev


def slot_notional_for(cfg, n_slots, lev=None):
    """Notional per level. n_slots = jumlah level entry yang dipasang."""
    if cfg.get('sizing_mode', 'budget') == 'legacy':
        return cfg['capital_usdt'] * cfg['qty_per_grid_pct'] * float(lev or cfg['leverage'])
    return grid_budget_notional(cfg, lev) / max(1, int(n_slots))


def grid_age_sec(grid):
    try:
        return (datetime.now() - datetime.fromisoformat(grid['created_at'])).total_seconds()
    except Exception:
        return 0.0


def cancel_stale_grid_limits(client, symbol, grid, harga, atr_v, dry_run=True, cfg=None):
    """Cancel pending entry limits that are far from current price (zombie orders)."""
    cfg = cfg or CFG
    if not grid or harga <= 0 or atr_v <= 0:
        return 0
    # v4.1: range grid memakai level FIXED yang sengaja jauh dari harga.
    # Cancel berbasis jarak ATR = churn cancel→replenish tiap poll (uji 12).
    if (grid.get('ladder_levels') or cfg.get('use_range_grid', True)) \
            and not cfg.get('stale_cancel_range_grid', False):
        return 0
    stale_dist = cfg.get('stale_atr_mult', 3.0) * atr_v
    n = 0
    for kind, levels in _entry_lists(grid):
        for lvl in levels:
            if lvl.get('filled') or not lvl.get('order_id'):
                continue
            if abs(harga - lvl['price']) <= stale_dist:
                continue
            oid = lvl.get('order_id')
            print(f"    ⚪ STALE cancel {kind} @ {lvl['price']:.6g} "
                  f"(dist={abs(harga - lvl['price']) / atr_v:.1f} ATR)")
            if not dry_run and oid and not str(oid).startswith(('DRY', '?')):
                try:
                    client.cancel_orders(symbol, [oid])
                except Exception as e:
                    print(f"    ⚠ stale cancel: {e}")
            lvl.update(order_id=None, client_oid=None, miss=0)
            n += 1
    if n:
        log_journal({'event': 'stale_limit_cancel', 'symbol': symbol, 'count': n})
    return n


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
    range_plan = None
    range_min = CFG['range_min_atr']
    use_rg = CFG.get('use_range_grid', True)

    # 1) Arah dari analisis: bullish kuat → long, bearish kuat → short
    if arah_det != 0 and ph and pl:
        mode, arah_trade = 'tren', arah_det
        hl, hh = (range_24h(candles) if CFG.get('range_source') == '24h'
                  else range_bounds(candles, arah_det, ph, pl))
        mid = (hl + hh) / 2
        if use_rg:
            range_plan = build_range_grid(arah_det, harga, hl, hh, atr_v)
            if range_plan and range_plan.get('ok'):
                grid = [(f'L{i+1}', px) for i, px in enumerate(
                    range_plan['buy_levels'] + range_plan['sell_levels'])]
                hl = range_plan['range_low']
                hh = range_plan['range_high']
                mid = range_plan['mid']
            else:
                grid = []
        else:
            grid = build_grid(arah_det, harga, hl, hh, atr_v)

    # Netral HANYA jika overall bukan long/short (arah_det==0 + label sideways)
    elif (arah_det == 0 and label == 'sideways' and CFG['sideways_enabled']
          and ph and pl and adx_v < CFG['adx_sideways_max'] and netral_allowed()):
        batas = range_bounds_sideways(candles, ph, pl)
        range_min = CFG['sideways_range_min_atr'] if not use_rg else CFG.get('min_range_atr_v4', 4.0)
        if batas is not None:
            hl, hh = batas
            if CFG.get('range_source') == '24h':
                hl, hh = range_24h(candles)
            mid = (hl + hh) / 2
            if hl < harga < hh:
                mode = 'netral'
                if use_rg:
                    range_plan = build_range_grid(0, harga, hl, hh, atr_v)
                    if range_plan and range_plan.get('ok'):
                        arah_trade = 0
                        grid = [(f'L{i+1}', px) for i, px in enumerate(
                            range_plan['buy_levels'] + range_plan['sell_levels'])]
                        hl = range_plan['range_low']
                        hh = range_plan['range_high']
                        mid = range_plan['mid']
                    else:
                        arah_trade = 0
                        grid = []
                else:
                    # legacy: satu sisi relatif mid
                    arah_trade = 1 if harga < mid else -1
                    if arah_trade > 0:
                        grid = build_grid(1, harga, hl, hh, atr_v, batas_atas=mid)
                    else:
                        grid = build_grid(-1, harga, hl, hh, atr_v, batas_bawah=mid)

    netral_blok = (arah_det == 0 and label == 'sideways' and CFG['sideways_enabled']
                   and not netral_allowed())
    # v4: range_min for layak uses min_range_atr_v4 when range grid on
    if use_rg:
        range_min = CFG.get('min_range_atr_v4', 4.0)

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

    cl0 = [x['c'] for x in candles]
    rsi0 = (rsi_series(cl0) or [None])[-1] if len(cl0) > 15 else None
    veto = trend_veto(candles, arah_det, harga, atr_v, adx_v, rsi0) if mode == 'tren' else []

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
    layak = all(syarat) and not ekstrem and not veto

    if not grid:
        zona = 'tanpa_grid'
    elif jarak_atr is not None and jarak_atr <= 1.0:
        zona = 'dekat_grid'
    else:
        zona = 'dalam_jangkauan'

    cl = [x['c'] for x in candles]
    rsi_all = rsi_series(cl) if len(cl) > 15 else []
    rsi_v = rsi_all[-1] if rsi_all else None

    alasan_final = tren['alasan']
    if veto:
        alasan_final = 'VETO: ' + ', '.join(veto)
    elif netral_blok:
        alasan_final = f"{alasan_final} | pasar tidak sideway semua"

    range_reject = None
    if range_plan and not range_plan.get('ok'):
        range_reject = range_plan.get('reason')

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
        'alasan_tren': alasan_final,
        'veto': veto,
        'range_plan': range_plan if (range_plan and range_plan.get('ok')) else None,
        'range_reject': range_reject,
    }
# ═══════════════════════════════════════════════════════════════
# SCREENER — dengan log alasan lengkap (patch #5)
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
    # Selalu hormati step (bisa lebih kasar dari precision)
    if st is not None and st > 0:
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
    # v5.1: worst-case slot = budget dibagi max_grids (level terbanyak)
    slot_notional = slot_notional_for(CFG, max(1, CFG.get('max_grids', 10)))

    candidates = []
    stats = {'total': 0, 'stbl': 0, 'bl': 0, 'rwa': 0, 'vol': 0, 'data': 0, 'min': 0, 'spread': 0}
    rejected = {'stablecoin': [], 'blacklist': [], 'rwa': [], 'vol': [],
                'data': [], 'spread': [], 'min': []}

    for symbol, inst in inst_map.items():
        stats['total'] += 1
        if not symbol.endswith('USDT'):
            continue
        base = symbol.replace('USDT', '').upper()

        if base in STABLECOIN:
            stats['stbl'] += 1
            if len(rejected['stablecoin']) < 3:
                rejected['stablecoin'].append(symbol)
            continue
        if base in blacklist:
            stats['bl'] += 1
            if len(rejected['blacklist']) < 3:
                rejected['blacklist'].append(symbol)
            continue
        if CFG['exclude_rwa'] and is_rwa_inst(inst) and base not in watchlist:
            stats['rwa'] += 1
            if len(rejected['rwa']) < 6:
                rejected['rwa'].append(symbol)
            continue

        t = ticker_map.get(symbol)
        if not t:
            stats['data'] += 1
            if len(rejected['data']) < 3:
                rejected['data'].append(symbol)
            continue

        vol24 = _f(t.get('turnover24h'))
        bid = _f(t.get('bid1Price'))
        ask = _f(t.get('ask1Price'))
        last = _f(t.get('lastPrice'))

        if vol24 < CFG['penyaring_vol_min_usdt']:
            stats['vol'] += 1
            if len(rejected['vol']) < 6:
                rejected['vol'].append(f"{symbol}({vol24/1e6:.2f}M)")
            continue
        if bid <= 0 or ask <= 0 or last <= 0:
            stats['data'] += 1
            if len(rejected['data']) < 3:
                rejected['data'].append(symbol)
            continue

        spread_bps = (ask - bid) / last * 10_000
        if spread_bps > CFG['max_spread_bps']:
            stats['spread'] += 1
            if len(rejected['spread']) < 3:
                rejected['spread'].append(f"{symbol}({spread_bps:.1f}bps)")
            continue

        min_notional = _f(inst.get('minOrderAmount')) or 5.0
        if min_notional > slot_notional * 0.9:
            stats['min'] += 1
            if len(rejected['min']) < 3:
                rejected['min'].append(symbol)
            continue
        qty_chk = snap_qty(slot_notional / last, inst)
        min_qty = _f(inst.get('minOrderQty'))
        if qty_chk <= 0 or (min_qty and qty_chk < min_qty):
            stats['min'] += 1
            if len(rejected['min']) < 3:
                rejected['min'].append(symbol)
            continue

        candidates.append({
            'symbol': symbol, 'base': base, 'last': last,
            'vol24': vol24, 'spread_bps': spread_bps,
        })

    print(f"  Universe: {stats['total']} | stablecoin: {stats['stbl']} | blacklist: {stats['bl']} "
          f"| RWA: {stats['rwa']} | vol rendah: {stats['vol']} | spread: {stats['spread']} "
          f"| data kosong: {stats['data']} | min-notional: {stats['min']}")
    print(f"  Threshold: vol≥${CFG['penyaring_vol_min_usdt']/1e6:.2f}M | "
          f"spread≤{CFG['max_spread_bps']}bps | "
          f"ATR {CFG['min_atr_pct']*100:.2f}–{CFG['max_atr_pct']*100:.2f}% | "
          f"skor≥{CFG['score_min']:.0f} | ADX≥{CFG['adx_trend_min']:.0f}")
    print(f"  Kandidat setelah filter awal: {len(candidates)} (dari {stats['total']})")

    if rejected['rwa']:
        print(f"    ↪ RWA: {', '.join(rejected['rwa'][:5])}")
    if rejected['vol']:
        print(f"    ↪ Vol rendah: {', '.join(rejected['vol'][:5])}")
    if rejected['spread']:
        print(f"    ↪ Spread: {', '.join(rejected['spread'][:3])}")
    if rejected['min']:
        print(f"    ↪ Min notional: {', '.join(rejected['min'][:3])}")

    candidates.sort(key=lambda x: x['vol24'], reverse=True)
    candidates = candidates[:CFG['penyaring_top_volume']]

    # v5: prefetch candle + hitung tren mayoritas pasar (hard→soft filter)
    print("  [HARD] kandidat volume/spread OK → soft filter teknikal + range grid")
    cmap, n_bull, n_bear, n_side, n_tot = {}, 0, 0, 0, 0
    for c in candidates:
        try:
            raw = client.get_candles(c['symbol'], limit=CFG['candle_limit'])
        except Exception:
            continue
        if not raw or len(raw) < max(100, CFG['candle_limit'] // 2):
            continue
        cmap[c['symbol']] = raw
        try:
            n_tot += 1
            lab = classify_trend(parse_candles(raw))['label']
            if lab == 'bullish':
                n_bull += 1
            elif lab == 'bearish':
                n_bear += 1
            else:
                n_side += 1
        except Exception:
            n_tot -= 1
    breadth = (n_side / n_tot) if n_tot else None
    counts = {'bull': n_bull, 'bear': n_bear, 'side': n_side}
    print(f"  [REZIM] mayoritas pasar: bull={n_bull} bear={n_bear} side={n_side} "
          f"(dari {n_tot} kandidat)")
    if CFG.get('regime_enabled', True):
        update_market_regime(client, breadth, counts=counts)
    mdir = market_direction()  # 'long' | 'short' | 'netral' | None
    print(f"  [ARAH BOT] → {(mdir or 'bebas').upper()} "
          f"(grid hanya arah ini)")

    deep_ok = []
    deep_reject = {'candle': 0, 'analyze': 0, 'layak': 0, 'atr_low': 0, 'atr_high': 0,
                   'arah': 0}
    deep_reject_samples = []

    for c in candidates:
        raw = cmap.get(c['symbol'])
        if not raw:
            deep_reject['candle'] += 1
            continue

        candles = parse_candles(raw)
        try:
            analysis = analyze_token(candles)
        except Exception as e:
            deep_reject['analyze'] += 1
            if len(deep_reject_samples) < 8:
                deep_reject_samples.append(f"{c['symbol']}(err {str(e)[:20]})")
            continue

        # Soft filter: harus layak untuk classic range grid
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
                deep_reject_samples.append(f"{c['symbol']}(ATR {atr_pct*100:.2f}% < {CFG['min_atr_pct']*100:.2f}%)")
            continue
        if atr_pct > CFG['max_atr_pct']:
            deep_reject['atr_high'] += 1
            if len(deep_reject_samples) < 8:
                deep_reject_samples.append(f"{c['symbol']}(ATR {atr_pct*100:.2f}% > {CFG['max_atr_pct']*100:.2f}%)")
            continue

        # Filter arah global: long → hanya tren long; short → hanya short; netral → netral
        if mdir == 'long' and not (analysis['mode'] == 'tren' and analysis.get('arah_trade', 0) > 0):
            deep_reject['arah'] += 1
            if len(deep_reject_samples) < 8:
                deep_reject_samples.append(f"{c['symbol']}(bukan long)")
            continue
        if mdir == 'short' and not (analysis['mode'] == 'tren' and analysis.get('arah_trade', 0) < 0):
            deep_reject['arah'] += 1
            if len(deep_reject_samples) < 8:
                deep_reject_samples.append(f"{c['symbol']}(bukan short)")
            continue
        if mdir == 'netral' and analysis['mode'] != 'netral':
            deep_reject['arah'] += 1
            if len(deep_reject_samples) < 8:
                deep_reject_samples.append(f"{c['symbol']}(bukan netral)")
            continue

        liq_bonus = min(math.log10(max(c['vol24'], 1e6) / 1e6) * 5, 15)
        analysis['final_score'] = analysis['skor'] + liq_bonus
        rp = analysis.get('range_plan') or {}
        # Soft score: range lebar fee-safe lebih baik untuk grid klasik
        if rp:
            analysis['final_score'] += min(20.0, rp.get('range_cost_ratio', 0) * 2.0)
            analysis['final_score'] += min(10.0, rp.get('width_atr', 0) * 0.5)
        analysis['symbol'] = c['symbol']
        analysis['vol24'] = c['vol24']
        analysis['spread_bps'] = c['spread_bps']
        analysis['atr_pct'] = atr_pct
        analysis['market_dir'] = mdir
        deep_ok.append(analysis)

    deep_ok.sort(key=lambda x: x['final_score'], reverse=True)

    print(f"  [SOFT] Eligible grid: {len(deep_ok)} "
          f"(gagal: candle={deep_reject['candle']} analyze={deep_reject['analyze']} "
          f"layak={deep_reject['layak']} atr_lo={deep_reject['atr_low']} "
          f"atr_hi={deep_reject['atr_high']} arah={deep_reject['arah']})")
    if deep_reject_samples:
        print(f"    ↪ Contoh gagal: {', '.join(deep_reject_samples[:6])}")

    for a in deep_ok[:10]:
        rp = a.get('range_plan') or {}
        n_g = rp.get('n_grids', '?')
        print(f"    ✅ {a['symbol']:15s} skor={a['final_score']:6.1f} "
              f"mode={a['mode']:6s} label={a['label']:8s} "
              f"atr={a['atr_pct']*100:5.2f}% adx={a['adx']:5.1f} grids={n_g}")

    picked = [a['symbol'] for a in deep_ok[:CFG['screener_max_symbols']]]
    print(f"  PICKED ({(mdir or 'bebas').upper()}): {picked}")
    return picked, {a['symbol']: a for a in deep_ok}, deep_reject, deep_reject_samples


# ═══════════════════════════════════════════════════════════════
# SCAN FULL REPORT
# ═══════════════════════════════════════════════════════════════
def scan_full_report(client):
    print(f"\n{'═' * 75}")
    print(f"  FULL SCAN REPORT")
    print(f"  Granularity: {CFG['granularity']} | Bars: {CFG['candle_limit']}")
    print(f"{'═' * 75}")

    orig_max = CFG['screener_max_symbols']
    CFG['screener_max_symbols'] = 9999
    try:
        picked, analyses, _, _ = screen_universe(client)
    finally:
        CFG['screener_max_symbols'] = orig_max

    print(f"\n{'─' * 75}")
    print(f"  RANKING ({len(picked)} token)")
    print(f"{'─' * 75}")
    print(f"  {'#':>3} {'Symbol':15s} {'Mode':8s} {'Label':10s} "
          f"{'Skor':>6s} {'ATR%':>6s} {'ADX':>5s} {'Vol(M)':>8s} {'Spr':>6s}")
    print(f"{'─' * 75}")
    for i, sym in enumerate(picked, 1):
        a = analyses.get(sym, {})
        print(f"  {i:>3} {sym:15s} {a.get('mode','?'):8s} {a.get('label','?'):10s} "
              f"{a.get('final_score', 0):>6.1f} {a.get('atr_pct', 0)*100:>5.2f}% "
              f"{a.get('adx', 0):>5.1f} {a.get('vol24', 0)/1e6:>7.1f}M "
              f"{a.get('spread_bps', 0):>5.1f}")
    print(f"{'─' * 75}\n")
    return picked, analyses


# ═══════════════════════════════════════════════════════════════
# PATCH #6: --diagnose
# ═══════════════════════════════════════════════════════════════
def cmd_diagnose(client):
    insts = client.get_instruments()
    tickers = client.get_tickers_all()
    ticker_map = {t['symbol']: t for t in tickers if t.get('symbol')}

    print(f"\n{'═' * 110}")
    print(f"  DIAGNOSE — semua pair Bitget Demo")
    print(f"  TF={CFG['granularity']} | Bars={CFG['candle_limit']} | "
          f"vol≥${CFG['penyaring_vol_min_usdt']/1e6:.2f}M | spr≤{CFG['max_spread_bps']}bps | "
          f"ATR {CFG['min_atr_pct']*100:.2f}–{CFG['max_atr_pct']*100:.2f}% | "
          f"skor≥{CFG['score_min']:.0f} | ADX≥{CFG['adx_trend_min']:.0f}")
    print(f"{'═' * 110}")
    print(f"  {'Symbol':14s} {'Vol(M)':>7s} {'Spr':>5s} {'ATR%':>6s} {'ADX':>5s} "
          f"{'Skor':>5s} {'Mode':8s} {'OK':3s} Alasan")
    print(f"{'─' * 110}")

    ok_count = 0
    for inst in insts:
        sym = inst.get('symbol')
        if not sym or not sym.endswith('USDT'):
            continue
        base = sym.replace('USDT', '').upper()

        if base in STABLECOIN:
            print(f"  {sym:14s} {'-':>7s} {'-':>5s} {'-':>6s} {'-':>5s} {'-':>5s} {'-':8s} {'NO':3s} stablecoin")
            continue
        if CFG['exclude_rwa'] and is_rwa_inst(inst):
            print(f"  {sym:14s} {'-':>7s} {'-':>5s} {'-':>6s} {'-':>5s} {'-':>5s} {'-':8s} {'NO':3s} RWA")
            continue

        t = ticker_map.get(sym)
        if not t:
            print(f"  {sym:14s} {'-':>7s} {'-':>5s} {'-':>6s} {'-':>5s} {'-':>5s} {'-':8s} {'NO':3s} no ticker")
            continue

        vol24 = _f(t.get('turnover24h'))
        bid = _f(t.get('bid1Price'))
        ask = _f(t.get('ask1Price'))
        last = _f(t.get('lastPrice'))
        vol_m = vol24 / 1e6
        spread_bps = ((ask - bid) / last * 10000) if last > 0 else 0

        if vol24 < CFG['penyaring_vol_min_usdt']:
            print(f"  {sym:14s} {vol_m:>7.2f}M {spread_bps:>4.1f} {'-':>6s} {'-':>5s} "
                  f"{'-':>5s} {'-':8s} {'NO':3s} vol {vol_m:.2f}M")
            continue
        if spread_bps > CFG['max_spread_bps']:
            print(f"  {sym:14s} {vol_m:>7.2f}M {spread_bps:>4.1f} {'-':>6s} {'-':>5s} "
                  f"{'-':>5s} {'-':8s} {'NO':3s} spread {spread_bps:.1f}bps")
            continue

        try:
            raw = client.get_candles(sym, limit=CFG['candle_limit'])
            if not raw or len(raw) < 100:
                print(f"  {sym:14s} {vol_m:>7.2f}M {spread_bps:>4.1f} {'-':>6s} {'-':>5s} "
                      f"{'-':>5s} {'-':8s} {'NO':3s} candle<100")
                continue
            candles = parse_candles(raw)
            a = analyze_token(candles)
        except Exception as e:
            print(f"  {sym:14s} {vol_m:>7.2f}M {spread_bps:>4.1f} {'-':>6s} {'-':>5s} "
                  f"{'-':>5s} {'-':8s} {'NO':3s} err {str(e)[:25]}")
            continue

        atr_pct = (a['atr'] / a['harga']) * 100 if a['harga'] > 0 else 0
        reasons = []
        if a['skor'] < CFG['score_min']:
            reasons.append(f"skor {a['skor']} < {CFG['score_min']}")
        if atr_pct < CFG['min_atr_pct'] * 100:
            reasons.append(f"ATR {atr_pct:.2f}% < {CFG['min_atr_pct']*100:.2f}%")
        if atr_pct > CFG['max_atr_pct'] * 100:
            reasons.append(f"ATR {atr_pct:.2f}% > {CFG['max_atr_pct']*100:.2f}%")
        if not a['layak']:
            reasons.append(a.get('alasan_tren', 'tidak layak'))

        layak = a['layak'] and not reasons
        if layak:
            ok_count += 1
        tag = 'YES' if layak else 'NO'
        print(f"  {sym:14s} {vol_m:>7.2f}M {spread_bps:>4.1f} {atr_pct:>5.2f}% "
              f"{a['adx']:>5.1f} {a['skor']:>5d} {a['mode']:8s} {tag:3s} "
              f"{', '.join(reasons) if reasons else 'OK'}")

    print(f"{'═' * 110}")
    print(f"  Layak: {ok_count} pair")
    print(f"{'═' * 110}\n")


# ═══════════════════════════════════════════════════════════════
# BACKTEST — classic range grid (offline, OHLC touch model)
# ═══════════════════════════════════════════════════════════════
def _bt_fee_roundtrip_frac(cfg=None):
    cfg = cfg or CFG
    return (cfg.get('maker_bps', 2) + cfg.get('taker_bps', 6)
            + 2 * cfg.get('slippage_bps', 3)) / 10_000.0


def backtest_range_grid(candles, cfg=None, capital=None):
    """Simulasi range grid bar-by-bar.

    Model fill (konservatif-sedang):
      - Entry long terisi jika bar.low <= entry_px
      - Entry short terisi jika bar.high >= entry_px
      - TP long terisi jika bar.high >= tp (setelah entry)
      - TP short terisi jika bar.low <= tp
      - Breakout: close inventory di close bar, fee taker
      - Satu posisi per sisi; max_open_entries dihormati
      - Grid di-rebuild hanya saat flat + sinyal layak baru
        atau setelah breakout/cooldown

    Return dict metrik + trades list.
    """
    cfg = cfg or CFG
    capital = float(capital if capital is not None else cfg.get('capital_usdt', 40))
    fee_rt = _bt_fee_roundtrip_frac(cfg)
    fee_one = fee_rt / 2.0
    lev = float(cfg.get('leverage', 10))
    qty_pct = float(cfg.get('qty_per_grid_pct', 0.03))
    lookback = max(120, min(250, len(candles) // 3))
    cooldown_bars = int(cfg.get('stop_cooldown_bars', 3))

    equity = capital
    peak = capital
    max_dd = 0.0
    trades = []
    open_long = []   # {entry, tp, qty}
    open_short = []
    grid = None
    cooldown_until_i = -1
    stats = {
        'bars': 0, 'signals': 0, 'grids_opened': 0, 'breakouts': 0,
        'cycles': 0, 'wins': 0, 'losses': 0,
        'long_cycles': 0, 'short_cycles': 0,
        'skip_narrow': 0, 'skip_other': 0,
    }

    def notional_qty(price):
        slot = capital * qty_pct * lev
        return slot / price if price > 0 else 0.0

    def close_pos(side, entry, exit_px, qty, reason, ts):
        nonlocal equity
        if side == 'long':
            gross = (exit_px - entry) * qty
        else:
            gross = (entry - exit_px) * qty
        fee = (entry + exit_px) * qty * fee_one
        net = gross - fee
        equity += net
        stats['cycles'] += 1
        if side == 'long':
            stats['long_cycles'] += 1
        else:
            stats['short_cycles'] += 1
        if net >= 0:
            stats['wins'] += 1
        else:
            stats['losses'] += 1
        trades.append({
            'ts': ts, 'side': side, 'entry': entry, 'exit': exit_px,
            'qty': qty, 'pnl': net, 'reason': reason,
        })
        return net

    for i in range(lookback, len(candles)):
        window = candles[: i + 1]
        bar = candles[i]
        hi, lo, cl, ts = bar['h'], bar['l'], bar['c'], bar['t']
        stats['bars'] += 1

        # 1) Manage open positions against this bar
        still_long = []
        for pos in open_long:
            if hi >= pos['tp']:
                close_pos('long', pos['entry'], pos['tp'], pos['qty'], 'tp', ts)
            else:
                still_long.append(pos)
        open_long = still_long

        still_short = []
        for pos in open_short:
            if lo <= pos['tp']:
                close_pos('short', pos['entry'], pos['tp'], pos['qty'], 'tp', ts)
            else:
                still_short.append(pos)
        open_short = still_short

        # 2) Breakout on active grid
        if grid and is_range_breakout(cl, grid, grid.get('atr'), cfg):
            for pos in open_long:
                close_pos('long', pos['entry'], cl, pos['qty'], 'breakout', ts)
            for pos in open_short:
                close_pos('short', pos['entry'], cl, pos['qty'], 'breakout', ts)
            open_long, open_short = [], []
            grid = None
            cooldown_until_i = i + cooldown_bars
            stats['breakouts'] += 1

        # 3) Fill pending entry levels if grid active
        if grid:
            pending_buys = list(grid.get('_pending_buys') or [])
            pending_sells = list(grid.get('_pending_sells') or [])
            new_buys, new_sells = [], []
            for entry_px, tp_px in pending_buys:
                if lo <= entry_px <= hi or lo <= entry_px:
                    # long entry touched
                    if len(open_long) < int(cfg.get('max_open_entries', 3)):
                        qty = notional_qty(entry_px)
                        if qty > 0:
                            open_long.append({'entry': entry_px, 'tp': tp_px, 'qty': qty})
                    # else drop (inventory cap sim)
                else:
                    new_buys.append((entry_px, tp_px))
            for entry_px, tp_px in pending_sells:
                if lo <= entry_px <= hi or hi >= entry_px:
                    if len(open_short) < int(cfg.get('max_open_entries', 3)):
                        qty = notional_qty(entry_px)
                        if qty > 0:
                            open_short.append({'entry': entry_px, 'tp': tp_px, 'qty': qty})
                else:
                    new_sells.append((entry_px, tp_px))
            grid['_pending_buys'] = new_buys
            grid['_pending_sells'] = new_sells

        # 4) Open new grid only when flat & no cooldown
        flat = (not open_long and not open_short
                and not (grid and (grid.get('_pending_buys') or grid.get('_pending_sells'))))
        if flat:
            grid = None
        if flat and i >= cooldown_until_i:
            try:
                a = analyze_token(window)
            except Exception:
                a = None
            if a and a.get('layak') and a.get('mode') in ('tren', 'netral'):
                stats['signals'] += 1
                plan = a.get('range_plan')
                if not plan or not plan.get('ok'):
                    arah = 0 if a['mode'] == 'netral' else a.get('arah_trade', 0)
                    plan = build_range_grid(
                        arah, a['harga'], a.get('HL'), a.get('HH'), a.get('atr') or 0, cfg=cfg)
                if plan and plan.get('ok'):
                    grid = dict(plan)
                    grid['_pending_buys'] = list(plan.get('buy_plan') or [])
                    grid['_pending_sells'] = list(plan.get('sell_plan') or [])
                    stats['grids_opened'] += 1
                else:
                    reason = (plan or {}).get('reason', 'no_plan')
                    if reason == 'range_too_narrow':
                        stats['skip_narrow'] += 1
                    else:
                        stats['skip_other'] += 1

        peak = max(peak, equity)
        dd = (equity - peak) / peak if peak > 0 else 0
        max_dd = min(max_dd, dd)

    # Flatten leftover at last close
    if candles:
        last = candles[-1]
        for pos in open_long:
            close_pos('long', pos['entry'], last['c'], pos['qty'], 'eod', last['t'])
        for pos in open_short:
            close_pos('short', pos['entry'], last['c'], pos['qty'], 'eod', last['t'])

    wins = stats['wins']
    losses = stats['losses']
    n = stats['cycles']
    total_pnl = equity - capital
    winrate = (100.0 * wins / n) if n else 0.0
    avg = (total_pnl / n) if n else 0.0
    return {
        'capital': capital,
        'equity': equity,
        'pnl': total_pnl,
        'pnl_pct': (total_pnl / capital * 100) if capital else 0,
        'max_dd_pct': max_dd * 100,
        'cycles': n,
        'wins': wins,
        'losses': losses,
        'winrate': winrate,
        'avg_pnl': avg,
        'stats': stats,
        'trades': trades,
        'lookback': lookback,
        'fee_rt_bps': fee_rt * 10_000,
    }


def export_backtest_trades_csv(trades, symbol, path=None):
    """Export list trade backtest ke CSV. Return path file."""
    import csv
    if not trades:
        return None
    ts_tag = datetime.now().strftime('%Y%m%d_%H%M%S')
    path = path or f"backtest_trades_{symbol}_{ts_tag}.csv"
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['symbol', 'ts_ms', 'datetime', 'side', 'entry', 'exit',
                    'qty', 'pnl', 'reason'])
        for tr in trades:
            dt = datetime.fromtimestamp(tr['ts'] / 1000.0).strftime('%Y-%m-%d %H:%M:%S')
            w.writerow([
                symbol, tr['ts'], dt, tr['side'],
                f"{tr['entry']:.10g}", f"{tr['exit']:.10g}",
                f"{tr['qty']:.10g}", f"{tr['pnl']:.6f}", tr['reason'],
            ])
    return path


def export_backtest_summary_csv(rows, path=None):
    """Export ringkasan multi-symbol ke CSV."""
    import csv
    if not rows:
        return None
    ts_tag = datetime.now().strftime('%Y%m%d_%H%M%S')
    path = path or f"backtest_summary_{ts_tag}.csv"
    fields = ['symbol', 'pnl', 'pnl_pct', 'max_dd_pct', 'cycles', 'wins',
              'losses', 'winrate', 'avg_pnl', 'signals', 'grids_opened',
              'breakouts', 'bars', 'status']
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        for r in rows:
            w.writerow(r)
    return path


def cmd_backtest(client, symbol, bars=None, export_csv=True, quiet=False):
    """Backtest range grid untuk satu simbol. Return result dict atau None."""
    sym = symbol.upper().strip()
    lim = int(bars or min(1000, CFG.get('candle_limit', 800)))
    lim = max(200, min(1000, lim))

    if not quiet:
        print(f"\n{'═' * 70}")
        print(f"  BACKTEST RANGE GRID  |  {sym}")
        print(f"  TF={CFG.get('granularity')}  bars={lim}  "
              f"USE_RANGE_GRID={CFG.get('use_range_grid')}  "
              f"modal={CFG.get('capital_usdt')}  lev={CFG.get('leverage')}")
        print(f"{'═' * 70}")

    try:
        raw = client.get_candles(sym, limit=lim)
    except Exception as e:
        if not quiet:
            print(f"  ❌ fetch candles: {e}")
        return None
    candles = parse_candles(raw)
    if len(candles) < 200:
        if not quiet:
            print(f"  ❌ candle kurang ({len(candles)}), butuh ≥200")
        return None

    t0 = datetime.fromtimestamp(candles[0]['t'] / 1000.0)
    t1 = datetime.fromtimestamp(candles[-1]['t'] / 1000.0)
    if not quiet:
        print(f"  Periode : {t0:%Y-%m-%d %H:%M} → {t1:%Y-%m-%d %H:%M}  ({len(candles)} bar)")

    result = backtest_range_grid(candles, CFG)
    result['symbol'] = sym
    result['bars'] = len(candles)
    result['period_start'] = t0.isoformat()
    result['period_end'] = t1.isoformat()
    st = result['stats']

    if not quiet:
        print(f"\n  ── HASIL ──")
        print(f"  Equity     : ${result['capital']:.2f} → ${result['equity']:.2f}")
        print(f"  PnL        : ${result['pnl']:+.4f}  ({result['pnl_pct']:+.2f}%)")
        print(f"  Max DD     : {result['max_dd_pct']:.2f}%")
        print(f"  Cycles     : {result['cycles']}  "
              f"(W {result['wins']} / L {result['losses']})  "
              f"WR {result['winrate']:.1f}%")
        print(f"  Avg/cycle  : ${result['avg_pnl']:+.4f}")
        print(f"  Long/Short : {st['long_cycles']} / {st['short_cycles']}")
        print(f"  Signals    : {st['signals']}  grids_opened={st['grids_opened']}  "
              f"breakouts={st['breakouts']}")
        print(f"  Skip       : narrow={st['skip_narrow']} other={st['skip_other']}")
        print(f"  Fee model  : {result['fee_rt_bps']:.1f} bps round-trip (maker+taker+slip×2)")

        if result['trades']:
            print(f"\n  ── last trades ──")
            for tr in result['trades'][-8:]:
                ts = datetime.fromtimestamp(tr['ts'] / 1000.0)
                print(f"    {ts:%m-%d %H:%M}  {tr['side']:5s}  "
                      f"{tr['entry']:.6g} → {tr['exit']:.6g}  "
                      f"pnl=${tr['pnl']:+.4f}  [{tr['reason']}]")

    csv_path = None
    if export_csv and result['trades']:
        csv_path = export_backtest_trades_csv(result['trades'], sym)
        result['trades_csv'] = csv_path
        if not quiet:
            print(f"\n  💾 trades CSV : {csv_path}")

    log_journal({
        'event': 'backtest_result',
        'symbol': sym,
        'pnl': result['pnl'],
        'pnl_pct': result['pnl_pct'],
        'max_dd_pct': result['max_dd_pct'],
        'cycles': result['cycles'],
        'winrate': result['winrate'],
        'bars': len(candles),
        'granularity': CFG.get('granularity'),
        'trades_csv': csv_path,
    })
    if not quiet:
        print(f"{'═' * 70}\n")
    return result


def cmd_backtest_multi(client, symbols=None, bars=None, top_n=None, export_csv=True):
    """Backtest multi-symbol: list eksplisit ATAU top screener.

    symbols: list string, atau None → pakai screen_universe / state
    top_n: batasi jumlah simbol (default HARD_MAX_SYMBOLS atau 5)
    """
    lim = int(bars or min(1000, CFG.get('candle_limit', 800)))
    top_n = int(top_n or CFG.get('hard_max_symbols') or 5)
    top_n = max(1, min(20, top_n))

    if symbols:
        syms = [s.upper().strip() for s in symbols if s and s.strip()]
        source = 'cli'
    else:
        print("\n  🔍 Screener untuk kandidat backtest...")
        try:
            picked, analyses, deep_reject, _ = screen_universe(client)
        except Exception as e:
            print(f"  ⚠ screen_universe gagal: {e}")
            picked = []
        if not picked:
            st = load_state()
            picked = list(st.get('symbols') or [])
            source = 'state'
        else:
            source = 'screener'
        syms = picked[:top_n]

    if not syms:
        print("❌ Tidak ada simbol. Pakai:")
        print("   python Bot-Tree.py --backtest BTCUSDT,ETHUSDT,SOLUSDT")
        print("   python Bot-Tree.py --backtest-multi")
        print("   python Bot-Tree.py --backtest-multi --top 5")
        return None

    print(f"\n{'═' * 70}")
    print(f"  BACKTEST MULTI  |  {len(syms)} simbol  source={source}")
    print(f"  TF={CFG.get('granularity')}  bars={lim}  modal/simbol=${CFG.get('capital_usdt')}")
    print(f"  Symbols: {', '.join(syms)}")
    print(f"{'═' * 70}")

    rows = []
    all_trades = []
    total_pnl = 0.0
    total_cycles = 0
    total_wins = 0
    total_losses = 0

    for i, sym in enumerate(syms, 1):
        print(f"\n  [{i}/{len(syms)}] {sym} ...")
        r = cmd_backtest(client, sym, bars=lim, export_csv=export_csv, quiet=False)
        if not r:
            rows.append({
                'symbol': sym, 'pnl': 0, 'pnl_pct': 0, 'max_dd_pct': 0,
                'cycles': 0, 'wins': 0, 'losses': 0, 'winrate': 0,
                'avg_pnl': 0, 'signals': 0, 'grids_opened': 0,
                'breakouts': 0, 'bars': 0, 'status': 'fail',
            })
            continue
        st = r['stats']
        rows.append({
            'symbol': sym,
            'pnl': round(r['pnl'], 6),
            'pnl_pct': round(r['pnl_pct'], 4),
            'max_dd_pct': round(r['max_dd_pct'], 4),
            'cycles': r['cycles'],
            'wins': r['wins'],
            'losses': r['losses'],
            'winrate': round(r['winrate'], 2),
            'avg_pnl': round(r['avg_pnl'], 6),
            'signals': st['signals'],
            'grids_opened': st['grids_opened'],
            'breakouts': st['breakouts'],
            'bars': r.get('bars', 0),
            'status': 'ok',
        })
        total_pnl += r['pnl']
        total_cycles += r['cycles']
        total_wins += r['wins']
        total_losses += r['losses']
        for tr in r.get('trades') or []:
            all_trades.append({**tr, 'symbol': sym})

    # Ranking
    ok_rows = [r for r in rows if r['status'] == 'ok']
    ok_rows_sorted = sorted(ok_rows, key=lambda x: x['pnl'], reverse=True)

    print(f"\n{'═' * 70}")
    print(f"  RINGKASAN MULTI-SYMBOL")
    print(f"{'═' * 70}")
    print(f"  {'Symbol':12s} {'PnL':>10s} {'PnL%':>8s} {'DD%':>7s} "
          f"{'Cyc':>5s} {'WR%':>6s} {'Sig':>5s} {'Brk':>4s}")
    print(f"  {'-'*12} {'-'*10} {'-'*8} {'-'*7} {'-'*5} {'-'*6} {'-'*5} {'-'*4}")
    for r in ok_rows_sorted:
        print(f"  {r['symbol']:12s} ${r['pnl']:+9.4f} {r['pnl_pct']:+7.2f}% "
              f"{r['max_dd_pct']:6.2f}% {r['cycles']:5d} {r['winrate']:5.1f}% "
              f"{r['signals']:5d} {r['breakouts']:4d}")
    fail_n = sum(1 for r in rows if r['status'] != 'ok')
    if fail_n:
        print(f"  ({fail_n} simbol gagal fetch/data)")

    wr = (100.0 * total_wins / total_cycles) if total_cycles else 0.0
    print(f"\n  TOTAL PnL   : ${total_pnl:+.4f}  (sum independen per simbol)")
    print(f"  TOTAL cycles: {total_cycles}  W {total_wins} / L {total_losses}  WR {wr:.1f}%")
    print(f"  Catatan    : PnL dijumlahkan independen (modal penuh per simbol), "
          f"bukan portfolio shared.")

    summary_csv = None
    trades_csv = None
    if export_csv:
        summary_csv = export_backtest_summary_csv(rows)
        if all_trades:
            ts_tag = datetime.now().strftime('%Y%m%d_%H%M%S')
            trades_csv = f"backtest_trades_multi_{ts_tag}.csv"
            import csv
            with open(trades_csv, 'w', newline='', encoding='utf-8') as f:
                w = csv.writer(f)
                w.writerow(['symbol', 'ts_ms', 'datetime', 'side', 'entry', 'exit',
                            'qty', 'pnl', 'reason'])
                for tr in all_trades:
                    dt = datetime.fromtimestamp(tr['ts'] / 1000.0).strftime('%Y-%m-%d %H:%M:%S')
                    w.writerow([
                        tr.get('symbol', ''), tr['ts'], dt, tr['side'],
                        f"{tr['entry']:.10g}", f"{tr['exit']:.10g}",
                        f"{tr['qty']:.10g}", f"{tr['pnl']:.6f}", tr['reason'],
                    ])
        print(f"\n  💾 summary CSV : {summary_csv}")
        if trades_csv:
            print(f"  💾 trades CSV  : {trades_csv}")

    log_journal({
        'event': 'backtest_multi_result',
        'symbols': syms,
        'total_pnl': total_pnl,
        'total_cycles': total_cycles,
        'winrate': wr,
        'summary_csv': summary_csv,
        'trades_csv': trades_csv,
    })
    print(f"{'═' * 70}\n")
    return {'rows': rows, 'total_pnl': total_pnl, 'summary_csv': summary_csv,
            'trades_csv': trades_csv}


# ═══════════════════════════════════════════════════════════════
# PATCH #7: --replay
# ═══════════════════════════════════════════════════════════════
def cmd_replay(client, symbol=None):
    symbols = [symbol.upper()] if symbol else list(load_state().get('symbols', []))
    if not symbols:
        print("❌ Tidak ada simbol. Pakai --replay BTCUSDT atau jalankan --scan dulu.")
        return

    for sym in symbols:
        print(f"\n{'═' * 70}")
        print(f"  REPLAY: {sym}")
        print(f"{'═' * 70}")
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

            print(f"  Window total    : {total}")
            print(f"  Pass tren       : {stats['tren']}")
            print(f"  Pass netral     : {stats['netral']}")
            print(f"  Skip            : {stats['skip']}")
            print(f"  Pass rate       : {pct:.1f}%")
            print(f"  Window lolos    : {len(contoh_lolos)}")
            if contoh_lolos[:5]:
                print(f"  5 contoh:")
                for ts, mode, skor in contoh_lolos[:5]:
                    dt = datetime.fromtimestamp(ts/1000).strftime('%Y-%m-%d %H:%M')
                    print(f"    {dt} | {mode:6s} skor={skor}")
        except Exception as e:
            print(f"  ❌ Error: {e}")


# ═══════════════════════════════════════════════════════════════
# PATCH #8: Telegram scan summary
# ═══════════════════════════════════════════════════════════════
def send_scan_summary_telegram(picked, analyses, deep_reject, deep_reject_samples):
    if not (CFG['telegram_token'] and CFG['telegram_chat_id']):
        return
    if not CFG.get('send_scan_telegram', True):
        return
    mdir = market_direction() or MARKET_REGIME.get('direction') or '?'
    lines = [
        f"📊 Classic Grid Scan @ {datetime.now().strftime('%H:%M:%S')}",
        f"Arah pasar: {str(mdir).upper()} "
        f"(bull {MARKET_REGIME.get('bull_pct', 0):.0%} / "
        f"bear {MARKET_REGIME.get('bear_pct', 0):.0%} / "
        f"side {MARKET_REGIME.get('side_pct', 0):.0%})",
        f"Modal ${CFG.get('capital_usdt')} | Lev {CFG.get('leverage')}x",
    ]
    if picked:
        lines.append(f"✅ {len(picked)} grid kandidat:")
        for sym in picked[:5]:
            a = analyses.get(sym, {})
            rp = a.get('range_plan') or {}
            lines.append(
                f"  {sym} {a.get('mode','?')} skor={a.get('final_score', a.get('skor','?'))} "
                f"grids={rp.get('n_grids', '?')}"
            )
    else:
        lines.append("⚠️ 0 eligible untuk grid")
    if deep_reject:
        lines.append(
            f"Filter: layak={deep_reject.get('layak',0)} "
            f"arah={deep_reject.get('arah',0)} "
            f"atr={deep_reject.get('atr_low',0)}/{deep_reject.get('atr_high',0)}"
        )
    if deep_reject_samples:
        lines.append(f"Contoh: {', '.join(deep_reject_samples[:3])}")
    telegram_alert("\n".join(lines), 'INFO')


# ═══════════════════════════════════════════════════════════════
# STATE
# ═══════════════════════════════════════════════════════════════
def load_state():
    if STATE_FILE.exists():
        try:
            st = json.loads(STATE_FILE.read_text(encoding='utf-8'))
            if isinstance(st, dict):
                return st
        except Exception as e:
            bak = STATE_FILE.with_suffix('.json.bak')
            if bak.exists():
                print(f"  ⚠ state corrupt ({e}), restore dari .bak")
                try:
                    return json.loads(bak.read_text(encoding='utf-8'))
                except Exception:
                    pass
            print(f"  ⚠ state corrupt — start fresh")
    return {}


def save_state(state):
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
    today = datetime.now().date().isoformat()
    daily = state.setdefault('daily_stats', {})

    if today not in daily:
        daily.clear()
        daily[today] = {
            'start_equity': total_eq, 'end_equity': total_eq,
            'cycles': 0, 'trades': 0, 'report_sent': False,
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
        print(f"  🚨 DAILY LOSS LIMIT {pnl_pct:.2%}")
        state['halted'] = True
        state['halted_reason'] = f'daily_dd_{pnl_pct:.2%}'
        log_journal({'event': 'daily_dd_limit', 'pnl_pct': pnl_pct})
        telegram_alert(f"🚨 DAILY LOSS: {pnl_pct:+.2%}\n"
                       f"Start ${d['start_equity']:.2f} → ${total_eq:.2f}", 'CRIT')
        return True
    return False


def maybe_send_daily_report(state, cfg):
    now = datetime.now()
    today = now.date().isoformat()
    daily = state.get('daily_stats', {}).get(today)
    if not daily or daily.get('report_sent') or now.hour < cfg['daily_report_hour']:
        return

    start = daily.get('start_equity', 0)
    end = daily.get('end_equity', 0)
    pnl = end - start
    pnl_pct = pnl / start * 100 if start > 0 else 0

    lines = [
        f"📊 DAILY REPORT {today}",
        f"Start ${start:.2f} → ${end:.2f}",
        f"PnL: ${pnl:+.2f} ({pnl_pct:+.2f}%)",
        f"Cycles: {daily.get('cycles', 0)}",
    ]
    for sym, ss in state.get('sym_state', {}).items():
        g = ss.get('grid')
        if g and (g.get('cycles_completed', 0) > 0 or g.get('total_pnl', 0) != 0):
            lines.append(f"  {sym}: {g['cycles_completed']} cyc, ${g.get('total_pnl', 0):+.4f}")

    telegram_alert("\n".join(lines), 'INFO')
    log_journal({'event': 'daily_report', 'date': today, 'pnl': pnl})
    daily['report_sent'] = True


def maybe_send_heartbeat(state, client, cfg):
    last = state.get('last_heartbeat', 0)
    now = time.time()
    if now - last < cfg['heartbeat_interval_sec']:
        return
    try:
        positions = [p for p in client.get_positions() if pos_qty_of(p) > 0]
        msg = (f"💓 Heartbeat\n"
               f"Equity: ${state.get('last_equity', 0):.2f} | "
               f"Cycles: {state.get('total_cycles', 0)} | "
               f"PnL: ${state.get('total_pnl', 0):+.4f}\n"
               f"Positions: {len(positions)}")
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

    # Open limit orders
    open_orders = []
    try:
        raw_orders = client.get_open_orders()
        for o in raw_orders:
            try:
                otype = str(o.get('orderType') or o.get('ordType') or '').lower()
                side = str(o.get('side') or '').lower()
                pos_side = str(o.get('posSide') or '').lower()
                px = _f(o.get('price') or o.get('orderPrice'))
                qty = _f(o.get('qty') or o.get('size') or o.get('orderQty'))
                filled = _f(o.get('filledQty') or o.get('execQty') or 0)
                sym = o.get('symbol') or '?'
                if qty <= 0:
                    continue
                open_orders.append({
                    'symbol': sym, 'side': side, 'pos_side': pos_side,
                    'type': otype or 'limit', 'price': px, 'qty': qty,
                    'filled': filled, 'oid': o.get('orderId'),
                })
            except (TypeError, ValueError):
                continue
    except Exception as e:
        print(f"  ⚠ get_open_orders: {e}")

    # Mark/last price cache for symbols we show
    price_cache = {}
    need_syms = {p['symbol'] for p in open_pos} | {o['symbol'] for o in open_orders}
    for sym in need_syms:
        mark = next((p['mark'] for p in open_pos if p['symbol'] == sym and p['mark'] > 0), 0)
        if mark > 0:
            price_cache[sym] = mark
            continue
        try:
            t = client.get_ticker(sym)
            if t:
                price_cache[sym] = _f(t.get('markPrice') or t.get('lastPrice') or t.get('last'))
        except Exception:
            price_cache[sym] = 0.0

    if not open_pos:
        print("  Positions: (none)")
    else:
        print(f"  Positions ({len(open_pos)} open):")
        for p in open_pos:
            pnl_sign = '+' if p['upnl'] >= 0 else ''
            now_px = p['mark'] if p['mark'] > 0 else price_cache.get(p['symbol'], 0)
            dist = ''
            if now_px > 0 and p['entry'] > 0:
                pct = (now_px - p['entry']) / p['entry'] * 100
                if p['side'] == 'short':
                    pct = -pct
                dist = f" | now ${now_px:.6g} ({pct:+.2f}%)"
            print(f"    {p['symbol']:12s} {p['side']:5s} | qty {p['qty']:.6f} | "
                  f"entry ${p['entry']:.6g}{dist} | "
                  f"PnL {pnl_sign}${p['upnl']:.2f}")

    if not open_orders:
        print("  Limits: (none)")
    else:
        print(f"  Limits ({len(open_orders)} open):")
        for o in open_orders[:30]:
            now_px = price_cache.get(o['symbol'], 0)
            dist = ''
            if now_px > 0 and o['price'] > 0:
                pct = (o['price'] - now_px) / now_px * 100
                dist = f" | now ${now_px:.6g} (limit {pct:+.2f}%)"
            side_lbl = o['pos_side'] or o['side'] or '?'
            print(f"    {o['symbol']:12s} {side_lbl:5s} {o['type']:6s} | "
                  f"qty {o['qty']:.6g} @ ${o['price']:.6g}{dist}")
        if len(open_orders) > 30:
            print(f"    … +{len(open_orders)-30} lagi")

    return open_pos


# ═══════════════════════════════════════════════════════════════
# PATCH #4: Startup reconciliation dengan filter owned
# ═══════════════════════════════════════════════════════════════
def startup_reconciliation(client, state, cfg):
    print("\n  🔄 STARTUP RECONCILIATION")
    try:
        positions = client.get_positions()
        orders = client.get_open_orders()
    except Exception as e:
        print(f"  ⚠ reconciliation gagal fetch: {e}")
        return state

    # PATCH #4: hanya simbol milik bot
    owned = set(state.get('symbols', [])) | set(state.get('picked', []))
    held = [p for p in positions if pos_qty_of(p) > 0 and p.get('symbol') in owned]
    ignored = [p for p in positions if pos_qty_of(p) > 0 and p.get('symbol') not in owned]

    print(f"  Posisi bot: {len(held)} | Posisi manual (diabaikan): {len(ignored)} | "
          f"Open orders: {len(orders)}")
    if ignored:
        syms = ', '.join(p.get('symbol', '?') for p in ignored[:5])
        print(f"    ℹ Diabaikan: {syms}")

    if not held and not orders:
        print("  ✅ Clean start")
        state['reconciled'] = True
        return state

    if cfg['auto_flatten_on_restart']:
        print(f"  🧹 AUTO_FLATTEN — flatten {len(held)} posisi bot")
        for p in held:
            sym = p.get('symbol')
            try:
                client.cancel_all(sym)
                for side in ('long', 'short'):
                    try:
                        client.close_position(sym, side)
                    except Exception:
                        pass
            except Exception as e:
                print(f"    ⚠ flatten {sym}: {e}")
        telegram_alert(f"🧹 Auto-flatten {len(held)} posisi", 'WARN')
        state['reconciled'] = True
        return state

    for p in held:
        qty = pos_qty_of(p)
        sym = p.get('symbol')
        side = pos_side_of(p)
        entry = _f(p.get('avgPrice'))
        ss = state.get('sym_state', {}).get(sym, {})
        grid = ss.get('grid')

        is_known = grid and any(
            l.get('filled')
            for _, ls in (('long', grid.get('buy_levels', [])),
                          ('short', grid.get('sell_levels', [])))
            for l in ls
        )
        print(f"    {'✓' if is_known else '⚠'} {sym} {side} qty={qty:.6f} "
              f"entry=${entry:.6g} — {'known' if is_known else 'ORPHAN'}")

        if not is_known:
            log_journal({'event': 'orphan_position', 'symbol': sym,
                         'side': side, 'qty': qty})
            telegram_alert(f"🚨 ORPHAN {sym} {side} qty={qty:.6f}\n"
                          f"Review manual sebelum resume.", 'CRIT')
            state['halted'] = True
            state['halted_reason'] = f'orphan_{sym}'
            state['reconciled'] = True
            return state

    state['reconciled'] = True
    print("  ✅ Reconciliation selesai")
    return state


# ═══════════════════════════════════════════════════════════════
# ORDER EXECUTION
# ═══════════════════════════════════════════════════════════════
def exec_order(client, symbol, side, pos_side, order_type, qty, price=None,
               reduce_only=False, dry_run=True, inst=None, stop_loss=None,
               take_profit=None, client_oid=None):
    qty_r = snap_qty(qty, inst)
    if qty_r <= 0:
        print(f"    ⚠ skip {symbol}: qty {qty:.8g} → 0")
        return None

    price_r = snap_price(price, inst) if price else None
    sl_r = snap_price(stop_loss, inst) if stop_loss else None
    tp_r = snap_price(take_profit, inst) if take_profit else None

    min_qty = _f((inst or {}).get('minOrderQty'))
    if min_qty and qty_r < min_qty:
        print(f"    ⚠ skip {symbol}: qty {qty_r} < minQty {min_qty}")
        return None
    if price_r and not reduce_only:
        min_amt = _f((inst or {}).get('minOrderAmount'))
        if min_amt and qty_r * price_r < min_amt:
            print(f"    ⚠ skip {symbol}: notional {qty_r*price_r:.2f} < minAmt {min_amt}")
            return None

    price_str = f'@{fmt_num(price_r)}' if price_r else ''
    sl_str = f' SL={fmt_num(sl_r)}' if sl_r else ''
    tp_str = f' TP={fmt_num(tp_r)}' if tp_r else ''
    pos_str = f" {pos_side}" if pos_side else ""
    print(f"    → {order_type.upper()} {side.upper()} {symbol} qty={fmt_num(qty_r)} "
          f"{price_str}{sl_str}{tp_str}{pos_str}{' reduceOnly' if reduce_only else ''}")

    if dry_run:
        return {'dry_run': True,
                'orderId': f"DRY-{int(time.time()*1000)}-{random.randint(0,999)}"}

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

    if not dry_run and sl_r and not client.sl_supported:
        try:
            client.place_plan_order(symbol, 'sell' if side == 'buy' else 'buy',
                                    pos_side, 'pos_loss', sl_r, qty_r)
            print(f"    ✅ SL plan @ {fmt_num(sl_r)}")
        except Exception as e:
            print(f"    ⚠ SL plan gagal: {e}")

    if not dry_run and tp_r and not client.tp_supported:
        try:
            client.place_plan_order(symbol, 'sell' if side == 'buy' else 'buy',
                                    pos_side, 'pos_profit', tp_r, qty_r)
            print(f"    ✅ TP plan @ {fmt_num(tp_r)}")
        except Exception as e:
            print(f"    ⚠ TP plan gagal: {e}")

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
    except Exception:
        pass
    if with_orders:
        try:
            for o in client.get_open_orders():
                if o.get('symbol'):
                    syms.add(o['symbol'])
        except Exception:
            pass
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
        'mode': mode, 'buy_levels': buy_levels, 'sell_levels': sell_levels,
        'tp_levels': [], 'range_low': hl, 'range_high': hh, 'mid': mid, 'atr': atr_v,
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
# GRID PLACEMENT
# ═══════════════════════════════════════════════════════════════
def place_entry(client, symbol, kind, price, tp_price, atr_v, cfg, inst, dry_run,
                slot_notional=None):
    if slot_notional and slot_notional > 0 and cfg.get('sizing_mode', 'budget') != 'legacy':
        # v5.1: qty per level dari budget margin (tanpa pembatas risk_per_trade)
        qty = slot_notional / price
    elif atr_v > 0 and cfg.get('risk_per_trade', 0) > 0:
        stop_dist = cfg['atr_stop_mult'] * atr_v
        risk_usdt = cfg['capital_usdt'] * cfg['risk_per_trade']
        qty_risk = risk_usdt / stop_dist if stop_dist > 0 else 0
        slot_value = cfg['capital_usdt'] * cfg['qty_per_grid_pct']
        qty_slot = (slot_value * cfg['leverage']) / price
        qty = min(qty_risk, qty_slot) if qty_risk > 0 else qty_slot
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
    use_rg = cfg.get('use_range_grid', True)

    specs = []  # (kind, price, tp_price|None)
    ladder_levels = []
    spacing = None
    n_grids = None
    plan = analysis.get('range_plan')

    if use_rg:
        if plan is None or not plan.get('ok'):
            # rebuild from HL/HH if analyze did not attach plan
            plan_arah = 0 if mode == 'netral' else arah
            plan = build_range_grid(plan_arah, harga, hl, hh, atr_v, cfg=cfg)
        if not plan or not plan.get('ok'):
            reason = (plan or {}).get('reason', 'no_plan')
            print(f"    ⚠ RANGE GRID reject: {reason}")
            log_grid_decision(symbol, analysis, plan or {'ok': False, 'reason': reason})
            return new_grid_state(mode, [], [], hl, hh, mid, atr_v), 0
        if mode == 'netral' and not client.is_hedge():
            print("    ⛔ Netral butuh HEDGE mode. Dilewati.")
            return new_grid_state(mode, [], [], hl, hh, mid, atr_v), 0
        hl = plan['range_low']
        hh = plan['range_high']
        mid = plan['mid']
        spacing = plan['spacing']
        n_grids = plan['n_grids']
        ladder_levels = list(plan.get('levels') or [])
        for px, tp in plan.get('buy_plan') or []:
            specs.append(('long', snap_price(px, inst), snap_price(tp, inst)))
        for px, tp in plan.get('sell_plan') or []:
            specs.append(('short', snap_price(px, inst), snap_price(tp, inst)))
        n_buy_plan = len(plan.get('buy_plan') or [])
        n_sell_plan = len(plan.get('sell_plan') or [])
        print(f"    📐 CLASSIC GRID {plan.get('mode_label', mode).upper()}")
        print(f"       range 24h: {hl:.6g} → {hh:.6g}  "
              f"({plan.get('width_atr', 0):.1f} ATR / {plan.get('width_pct', 0)*100:.2f}%)")
        print(f"       grids={n_grids} spacing={spacing:.6g}  "
              f"entries: {n_buy_plan} BUY + {n_sell_plan} SELL  "
              f"(modal ${cfg.get('capital_usdt')} lev {cfg.get('leverage')}x)")
        log_grid_decision(symbol, analysis, plan)
    else:
        if mode == 'tren':
            if arah > 0:
                specs += [('long', px, None) for _, px in build_grid(1, harga, hl, hh, atr_v)]
            else:
                specs += [('short', px, None) for _, px in build_grid(-1, harga, hl, hh, atr_v)]
        elif mode == 'netral':
            if not client.is_hedge():
                print("    ⛔ Netral butuh HEDGE mode. Dilewati.")
                return new_grid_state(mode, [], [], hl, hh, mid, atr_v), 0
            specs += [('long', px, None) for _, px in build_grid(1, harga, hl, hh, atr_v, batas_atas=hh)]
            specs += [('short', px, None) for _, px in build_grid(-1, harga, hl, hh, atr_v, batas_bawah=hl)]

    lev_eff = analysis.get('lev_ex') or cfg['leverage']
    slot_notional = slot_notional_for(cfg, len(specs), lev_eff)
    print(f"       sizing: {len(specs)} level × ${slot_notional:.2f} notional "
          f"(budget ${grid_budget_notional(cfg, lev_eff):.2f} @ {lev_eff}x, "
          f"margin ≈ ${cfg['capital_usdt'] * cfg.get('grid_alloc_pct', 0.5):.2f})")

    temp_grid = new_grid_state(mode, [], [], hl, hh, mid, atr_v)
    if ladder_levels:
        temp_grid['ladder_levels'] = ladder_levels
        temp_grid['spacing'] = spacing
        temp_grid['n_grids'] = n_grids
    for kind, price, _tp in specs:
        (temp_grid['buy_levels'] if kind == 'long' else temp_grid['sell_levels']).append(
            make_level(price))

    buy_levels, sell_levels, n_placed = [], [], 0
    for kind, price, tp_hint in specs:
        if tp_hint is not None:
            tp_price = tp_hint
        else:
            tp_price = calculate_tp_price(price, temp_grid, is_long=(kind == 'long'))
        oid, coid = place_entry(client, symbol, kind, price, tp_price, atr_v,
                                cfg, inst, dry_run, slot_notional=slot_notional)
        lvl = make_level(price, oid, coid)
        if oid:
            n_placed += 1
        else:
            lvl['fail'] = 1
        (buy_levels if kind == 'long' else sell_levels).append(lvl)

    n_buy = sum(1 for l in buy_levels if l['order_id'])
    n_sell = sum(1 for l in sell_levels if l['order_id'])
    if n_placed == 0:
        print(f"    ⚠ CLASSIC GRID {mode.upper()}: 0 limit terpasang — cek min notional / reject")
    else:
        print(f"    📊 CLASSIC GRID AKTIF {mode.upper()}: "
              f"{n_buy} BUY limit + {n_sell} SELL limit terpasang (TP level tetangga)")

    grid_state = new_grid_state(mode, buy_levels, sell_levels, hl, hh, mid, atr_v)
    grid_state['slot_notional'] = slot_notional
    grid_state['paused'] = False
    if ladder_levels:
        grid_state['ladder_levels'] = ladder_levels
        grid_state['spacing'] = spacing
        grid_state['n_grids'] = n_grids
        grid_state['status'] = 'active'
    return grid_state, n_placed


def replenish_grid(client, symbol, sym_state, analysis, cfg, inst, dry_run=True):
    grid = sym_state.get('grid')
    if not grid or dry_run:
        return 0
    if grid.get('paused'):
        return 0
    if time.time() < sym_state.get('cooldown_until', 0):
        return 0
    if grid_inventory_value(grid) >= max_inventory_value(cfg) * 0.90:
        return 0
    if grid.get('mode') == 'netral' and not client.is_hedge():
        return 0

    harga = analysis['harga']
    slot_n = grid.get('slot_notional')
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
                                    atr_v, cfg, inst, dry_run, slot_notional=slot_n)
            if oid:
                lvl['order_id'], lvl['client_oid'], lvl['miss'], lvl['fail'] = oid, coid, 0, 0
                n += 1
            else:
                lvl['fail'] = lvl.get('fail', 0) + 1
    if n:
        print(f"    ♻️  Replenish: {n} order")
        log_journal({'event': 'grid_replenish', 'symbol': symbol, 'orders': n})
    return n


# ═══════════════════════════════════════════════════════════════
# TAKE PROFIT
# ═══════════════════════════════════════════════════════════════
def calculate_tp_price(entry_price, grid, is_long=True):
    min_pct = CFG['tp_min_pct']
    # v4: prefer full ladder if present
    ladder = grid.get('ladder_levels') or []
    levels = sorted({float(p) for p in ladder if p is not None and p != entry_price})
    if not levels:
        levels = sorted({l['price'] for _, ls in _entry_lists(grid) for l in ls
                         if l['price'] != entry_price})
    hh, hl, mid = grid.get('range_high'), grid.get('range_low'), grid.get('mid')
    netral = grid.get('mode') == 'netral'
    atr_v = grid.get('atr') or 0.0
    spacing = grid.get('spacing')

    if is_long:
        floor_px = entry_price * (1 + min_pct)
        cands = [p for p in levels if p >= floor_px]
        if cands:
            return min(cands)
        extra = ([mid] if (netral and mid) else []) + ([hh] if hh else [])
        extra = [p for p in extra if p >= floor_px]
        if extra:
            return min(extra)
        if spacing and spacing > 0:
            return entry_price + spacing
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
    if spacing and spacing > 0:
        return max(entry_price - spacing, entry_price * 0.5)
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

    open_orders, history, positions = [], [], []
    try:
        open_orders = client.get_open_orders(symbol)
    except Exception as e:
        print(f"    ⚠ sync open_orders: {e}")
    try:
        history = client.get_history_orders(symbol, limit=100)
    except Exception as e:
        print(f"    ⚠ sync history: {e}")
    try:
        positions = client.get_positions(symbol)
    except Exception as e:
        print(f"    ⚠ sync positions: {e}")
        # tanpa posisi, qty-diff tidak bisa dihitung
        if not open_orders and not history:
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
    pos_qty_prev = sym_state.get('pos_qty_prev') or {'long': 0.0, 'short': 0.0}

    # Kumpulkan orderId yang kita kenal (entry + TP) untuk filter fills
    our_order_ids = set()
    for _, levels in _entry_lists(grid):
        for lvl in levels:
            if lvl.get('order_id'):
                our_order_ids.add(str(lvl['order_id']))
            if lvl.get('client_oid'):
                our_order_ids.add(str(lvl['client_oid']))
    for tp in grid.get('tp_levels') or []:
        if tp.get('order_id'):
            our_order_ids.add(str(tp['order_id']))
        if tp.get('entry_order_id'):
            our_order_ids.add(str(tp['entry_order_id']))
    # Timestamp paling awal entry filled (filter fills by time)
    earliest_fill_ts = None
    for _, levels in _entry_lists(grid):
        for lvl in levels:
            if lvl.get('filled') and lvl.get('filled_at'):
                try:
                    ts = datetime.fromisoformat(lvl['filled_at']).timestamp()
                    if earliest_fill_ts is None or ts < earliest_fill_ts:
                        earliest_fill_ts = ts
                except Exception:
                    pass

    def _collect_close_pnl(fills, closed_qty_hint=None):
        """PnL close dari fills Bitget.

        Prioritas:
          1) fill dengan orderId/clientOid milik bot (entry/TP kita)
          2) fill symbol sama + execPnl != 0 terbaru (SL/TP exchange
             sering tidak punya orderId di grid) — max 2 fills terbaru
             dalam window 10 menit.

        Selalu filter symbol dulu agar tidak campur pair.
        """
        now_ts = time.time()
        scored = []  # (priority, -abs_pnl, -ts, ep, px, reason_hint)
        for f in fills:
            fsym = str(f.get('symbol') or f.get('instId') or f.get('s') or '')
            if fsym and symbol not in fsym and fsym not in symbol:
                continue
            ep = _f(f.get('execPnl'))
            if ep == 0:
                continue
            px = _f(f.get('execPrice'))
            oid = str(f.get('orderId') or '')
            client_oid = str(f.get('clientOid') or '')
            is_ours = (oid in our_order_ids) or (client_oid in our_order_ids)

            try:
                ft = int(f.get('createdTime') or f.get('updatedTime') or f.get('execTime') or 0)
                if ft > 1e12:
                    ft = ft / 1000.0
            except Exception:
                ft = 0.0

            ttype = str(f.get('tradeSide') or f.get('orderType') or
                        f.get('posSide') or f.get('execType') or '').lower()
            reason_hint = 'close'
            if any(k in ttype for k in ('sl', 'loss', 'stop')):
                reason_hint = 'sl'
            elif any(k in ttype for k in ('tp', 'profit', 'take')):
                reason_hint = 'tp'

            if is_ours:
                prio = 0  # terbaik
            else:
                # Exchange SL/TP: terima jika baru (≤10 menit) ATAU setelah entry kita
                if ft > 0 and (now_ts - ft) > 600:
                    if earliest_fill_ts and ft >= earliest_fill_ts - 5:
                        pass  # masih setelah entry
                    else:
                        continue
                prio = 1

            scored.append((prio, -abs(ep), -ft, ep, px, reason_hint))

        if not scored:
            return 0.0, None, 'close', 0

        scored.sort()  # prio 0 dulu, lalu |pnl| terbesar, lalu terbaru
        # Ambil fills prioritas terbaik; untuk prio1 max 2 fills terbaru
        best_prio = scored[0][0]
        chosen = [s for s in scored if s[0] == best_prio]
        if best_prio == 1:
            chosen = chosen[:2]

        total = 0.0
        exit_px = None
        reason = 'close'
        best_abs = 0.0
        for _, _, _, ep, px, rh in chosen:
            total += ep
            if px > 0 and abs(ep) >= best_abs:
                best_abs = abs(ep)
                exit_px = px
            if rh in ('sl', 'tp'):
                reason = rh
        return total, exit_px, reason, len(chosen)

    # ── Entry fill sync ──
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
                    print(f"    ⚠ {kind.upper()} {str(oid)[:8]} hilang — reset")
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
                print(f"    🟢 ENTRY FILLED {kind.upper()} @ {lvl['fill_price']:.6g} qty={exec_qty:.6g}")
                telegram_alert(f"🟢 Entry {symbol} {kind} @ {lvl['fill_price']:.6g}", 'OK')
            elif status in ('canceled', 'cancelled'):
                print(f"    ⚪ {kind.upper()} canceled: {lvl['price']:.6g}")
                lvl.update(order_id=None, client_oid=None)

    # ── Fallback: posisi ada di Bitget tapi level belum marked filled (history gagal / lag) ──
    if not unknown_side:
        for kind, levels in _entry_lists(grid):
            exchange_qty = float(pos_qty.get(kind) or 0)
            if exchange_qty <= 0:
                continue
            state_qty = sum(float(l.get('filled_qty') or 0) for l in levels if l.get('filled'))
            if state_qty + 1e-12 >= exchange_qty:
                continue
            # Mark oldest unfilled-but-not-open levels as filled (FIFO) until qty matches
            need = exchange_qty - state_qty
            for lvl in levels:
                if need <= 0:
                    break
                if lvl.get('filled'):
                    continue
                oid = lvl.get('order_id')
                if oid and oid in open_ids:
                    continue  # masih open di book
                # Anggap filled (history tidak tersedia / order hilang dari open)
                fill_px = lvl['price']
                # Coba harga dari history jika ada
                if oid and oid in history_map:
                    fill_px = order_avg_price(history_map[oid]) or fill_px
                    eq = order_exec_qty(history_map[oid])
                    if eq > 0:
                        need_take = min(need, eq)
                    else:
                        need_take = need
                else:
                    need_take = need
                lvl['filled'] = True
                lvl['filled_qty'] = need_take
                lvl['fill_price'] = fill_px
                lvl['filled_at'] = datetime.now().isoformat()
                lvl['order_id'] = oid  # keep for fills filter
                print(f"    🟢 ENTRY FILLED (reconcile) {kind.upper()} @ {fill_px:.6g} qty={need_take:.6g}")
                telegram_alert(f"🟢 Entry {symbol} {kind} @ {fill_px:.6g} [reconcile]", 'OK')
                log_journal({'event': 'entry_reconcile', 'symbol': symbol, 'side': kind,
                             'price': fill_px, 'qty': need_take})
                need -= need_take

    # ── Deteksi close (partial/full) via penurunan pos_qty — selalu, independent tp_supported ──
    if not unknown_side:
        for kind in ('long', 'short'):
            prev_q = float(pos_qty_prev.get(kind) or 0)
            curr_q = float(pos_qty.get(kind) or 0)
            # Hanya jika sebelumnya ada inventory bot di sisi ini
            has_bot_inv = any(
                l.get('filled') for l in (
                    grid.get('buy_levels') if kind == 'long' else grid.get('sell_levels')
                ) or []
            ) or any(tp.get('side') == kind for tp in grid.get('tp_levels') or [])
            if not has_bot_inv:
                continue
            if prev_q > 0 and curr_q < prev_q - 1e-12:
                closed_qty = prev_q - curr_q
                # Anti double-count: kunci (side, prev_q, curr_q) hanya diproses 1x
                debounce_key = f"{kind}:{prev_q:.8g}->{curr_q:.8g}"
                last_keys = sym_state.setdefault('_close_keys', [])
                if debounce_key in last_keys:
                    print(f"    ⏭ close {kind} skip duplicate ({debounce_key})")
                    continue
                last_keys.append(debounce_key)
                sym_state['_close_keys'] = last_keys[-20:]  # keep last 20

                close_pnl, exit_px, close_reason, n_match = 0.0, None, 'close', 0
                try:
                    fills = client.get_fills(symbol, limit=50)
                    close_pnl, exit_px, close_reason, n_match = _collect_close_pnl(
                        fills, closed_qty_hint=closed_qty)
                except Exception as fe:
                    print(f"    ⚠ fills fetch (qty-diff): {fe}")

                levels = grid.get('buy_levels') if kind == 'long' else grid.get('sell_levels')
                # Entry price rata-rata dari level filled (untuk log)
                filled_lvls = [l for l in (levels or []) if l.get('filled') and float(l.get('filled_qty') or 0) > 0]
                if filled_lvls:
                    tot_q = sum(float(l.get('filled_qty') or 0) for l in filled_lvls)
                    entry_px = sum(float(l.get('fill_price') or l['price']) * float(l.get('filled_qty') or 0)
                                   for l in filled_lvls) / tot_q if tot_q > 0 else filled_lvls[0].get('fill_price') or filled_lvls[0]['price']
                else:
                    entry_px = grid.get('mid') or 0.0

                # SATU cycle per penurunan qty (bukan per level)
                if n_match > 0 and close_pnl != 0:
                    net = close_pnl  # full PnL dari fills, jangan di-share per level
                    src = 'bitget_fills'
                else:
                    px = exit_px or grid.get('mid') or entry_px
                    if kind == 'long':
                        pnl_gross = (px - entry_px) * closed_qty
                    else:
                        pnl_gross = (entry_px - px) * closed_qty
                    fee = (entry_px + px) * closed_qty * (cfg['maker_bps'] + cfg['taker_bps']) / 20_000
                    net = pnl_gross - fee
                    src = 'estimate'

                grid['total_pnl'] = grid.get('total_pnl', 0.0) + net
                cycles += 1
                grid['cycles_completed'] = grid.get('cycles_completed', 0) + 1
                sym_state['session_cycles'] = int(sym_state.get('session_cycles') or 0) + 1
                sym_state['session_pnl'] = float(sym_state.get('session_pnl') or 0.0) + float(net)
                print(f"    🔵 CLOSE ({close_reason}) {kind} qty={closed_qty:.6g} "
                      f"entry={entry_px:.6g} exit={exit_px if exit_px is not None else '?'} "
                      f"PnL=${net:+.4f} [{src}]")
                log_journal({'event': 'grid_cycle_complete', 'symbol': symbol,
                             'side': kind, 'entry': entry_px, 'exit': exit_px,
                             'qty': closed_qty, 'pnl_net': round(net, 6),
                             'source': src, 'exit_reason': close_reason})
                telegram_alert(
                    f"✅ Cycle {symbol} {kind} ({close_reason}): ${net:+.4f} USDT", 'OK')

                # Kurangi filled_qty di level (FIFO) tanpa menambah cycle lagi
                remain = closed_qty
                for lvl in (levels or []):
                    if remain <= 0 or not lvl.get('filled'):
                        continue
                    fq = float(lvl.get('filled_qty') or 0)
                    if fq <= 0:
                        continue
                    take = min(fq, remain)
                    remain -= take
                    if take >= fq - 1e-12:
                        reset_level(lvl)
                    else:
                        lvl['filled_qty'] = fq - take
                # Bersihkan TP levels sisi ini jika full flat
                if curr_q <= 0:
                    tp_ids = [tp.get('order_id') for tp in grid['tp_levels']
                              if tp.get('side') == kind and tp.get('order_id') in open_ids]
                    if tp_ids and not dry_run:
                        client.cancel_orders(symbol, tp_ids)
                    grid['tp_levels'] = [tp for tp in grid['tp_levels'] if tp.get('side') != kind]
                    grid['flat_miss'][kind] = 0

    # ── Manual TP orders (hanya jika inline TP tidak didukung) ──
    if not client.tp_supported:
        for kind, levels in _entry_lists(grid):
            for lvl in levels:
                if not lvl.get('filled') or lvl.get('tp_fail', 0) >= 5:
                    continue
                if any(tp.get('level_price') == lvl['price'] and tp.get('side') == kind
                       for tp in grid['tp_levels']):
                    continue
                _place_tp(client, symbol, grid, kind, lvl, cfg, inst, dry_run)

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
                    print(f"    ⚠ TP {str(oid)[:8]} hilang")
                else:
                    remaining_tp.append(tp)
                continue

            status = order_status(hist)
            exec_qty = order_exec_qty(hist)
            if status in FILLED_STATES and exec_qty > 0:
                exit_px = order_avg_price(hist) or tp['tp_price']
                net = None
                try:
                    fills = client.get_fills(symbol, limit=20, order_id=oid)
                    for f in fills:
                        ep = _f(f.get('execPnl'))
                        if ep != 0:
                            net = (net or 0) + ep
                except Exception:
                    pass
                if net is None:
                    if side == 'long':
                        pnl_gross = (exit_px - tp['entry_price']) * exec_qty
                    else:
                        pnl_gross = (tp['entry_price'] - exit_px) * exec_qty
                    fee = (tp['entry_price'] + exit_px) * exec_qty * (cfg['maker_bps'] / 10_000)
                    net = pnl_gross - fee
                grid['total_pnl'] = grid.get('total_pnl', 0.0) + net
                sisa = tp['qty'] - exec_qty

                if sisa > tp['qty'] * 0.01:
                    if lvl:
                        lvl['filled_qty'] = sisa
                        lvl['tp_fail'] = 0
                    continue

                print(f"    🔵 TP/SL FILLED {side} entry={tp['entry_price']:.6g} "
                      f"exit={exit_px:.6g} PnL=${net:+.4f}")
                cycles += 1
                grid['cycles_completed'] = grid.get('cycles_completed', 0) + 1
                try:
                    sym_state['session_cycles'] = int(sym_state.get('session_cycles') or 0) + 1
                    sym_state['session_pnl'] = float(sym_state.get('session_pnl') or 0.0) + float(net)
                except Exception:
                    pass
                log_journal({'event': 'grid_cycle_complete', 'symbol': symbol,
                             'side': side, 'entry': tp['entry_price'], 'exit': exit_px,
                             'qty': exec_qty, 'pnl_net': round(net, 6)})
                telegram_alert(f"✅ Cycle {symbol} {side}: {net:+.4f} USDT", 'OK')
                if lvl:
                    reset_level(lvl)
            elif status in ('canceled', 'cancelled'):
                pass
            else:
                remaining_tp.append(tp)

        grid['tp_levels'] = remaining_tp

    # ── Backup: flat penuh (qty=0 berturut-turut) jika qty-diff belum tangkap ──
    if not unknown_side:
        for kind, levels in _entry_lists(grid):
            has_filled = any(l.get('filled') for l in levels)
            has_tp = any(tp.get('side') == kind for tp in grid['tp_levels'])
            has_state = has_filled or has_tp

            if has_state and pos_qty[kind] <= 0:
                grid['flat_miss'][kind] = grid['flat_miss'].get(kind, 0) + 1
                # Threshold 2: qty-diff biasanya sudah tangkap di cycle pertama
                if grid['flat_miss'][kind] >= 2:
                    bitget_pnl, exit_px, exit_reason, n_match = 0.0, None, 'flat', 0
                    try:
                        fills = client.get_fills(symbol, limit=50)
                        bitget_pnl, exit_px, exit_reason, n_match = _collect_close_pnl(fills)
                    except Exception as fe:
                        print(f"    ⚠ fills fetch (flat): {fe}")

                    for lvl in levels:
                        if not lvl.get('filled'):
                            continue
                        entry_px = lvl.get('fill_price') or lvl['price']
                        qty = lvl.get('filled_qty', 0)
                        if n_match > 0 and bitget_pnl != 0:
                            net = bitget_pnl
                            src = 'bitget_fills'
                            bitget_pnl = 0.0  # sekali saja
                        else:
                            px = exit_px or grid.get('mid') or entry_px
                            if kind == 'long':
                                pnl_gross = (px - entry_px) * qty
                            else:
                                pnl_gross = (entry_px - px) * qty
                            fee = (entry_px + px) * qty * (cfg['maker_bps'] + cfg['taker_bps']) / 20_000
                            net = pnl_gross - fee
                            src = 'estimate_mid'
                        grid['total_pnl'] = grid.get('total_pnl', 0.0) + net
                        cycles += 1
                        grid['cycles_completed'] = grid.get('cycles_completed', 0) + 1
                        try:
                            sym_state['session_cycles'] = int(sym_state.get('session_cycles') or 0) + 1
                            sym_state['session_pnl'] = float(sym_state.get('session_pnl') or 0.0) + float(net)
                        except Exception:
                            pass
                        print(f"    🔵 CYCLE (flat/{exit_reason}) {kind} "
                              f"entry={entry_px:.6g} exit={exit_px if exit_px is not None else '?'} "
                              f"PnL=${net:+.4f} [{src}]")
                        log_journal({'event': 'grid_cycle_complete', 'symbol': symbol,
                                     'side': kind, 'entry': entry_px, 'exit': exit_px,
                                     'qty': qty, 'pnl_net': round(net, 6),
                                     'source': src, 'exit_reason': exit_reason})
                        telegram_alert(
                            f"✅ Cycle {symbol} {kind} ({exit_reason}): ${net:+.4f} USDT", 'OK')
                        reset_level(lvl)

                    tp_ids = [tp.get('order_id') for tp in grid['tp_levels']
                              if tp.get('side') == kind and tp.get('order_id') in open_ids]
                    if tp_ids and not dry_run:
                        client.cancel_orders(symbol, tp_ids)
                    grid['tp_levels'] = [tp for tp in grid['tp_levels'] if tp.get('side') != kind]
                    grid['flat_miss'][kind] = 0
            else:
                grid['flat_miss'][kind] = 0

    # Simpan pos_qty untuk cycle berikutnya
    sym_state['pos_qty_prev'] = dict(pos_qty)

    inv_value = grid_inventory_value(grid)
    max_inv = max_inventory_value(cfg)
    if inv_value >= max_inv * 0.90:
        print(f"    🛡 Inventory cap {inv_value:.2f}/{max_inv:.2f}")
        for kind, levels in _entry_lists(grid):
            for lvl in levels:
                oid = lvl.get('order_id')
                if oid and not lvl.get('filled') and oid in open_ids:
                    client.cancel_orders(symbol, [oid])
                    print(f"    ⚪ Cancel {kind.upper()} @ {lvl['price']:.6g}")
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
        print(f"    [DRY] cancel {len(ids)} + close {side}")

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
            print(f"    🔴 TRAIL STOP {side.upper()} @ {curr:.6g}")
            stop_out_side(client, symbol, sym_state, side, dry_run)
            log_journal({'event': 'trail_stop_hit', 'symbol': symbol, 'side': side,
                         'entry': entry, 'exit': curr, 'pnl': round(pnl, 4)})
            telegram_alert(f"🔴 Trail stop {symbol} {side.upper()}: {pnl:+.2f}", 'WARN')
            trend.pop(side, None)
            continue

        if new_stop != prev_stop:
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
    threshold = CFG['emergency_single_bar_pct']
    if CFG['emergency_use_adaptive']:
        recent = candles[-50:] if len(candles) >= 50 else candles
        atr_avg = atr_value(recent, CFG['atr_period'])
        if atr_avg > 0:
            adaptive = CFG['emergency_atr_mult'] * (atr_avg / prev_c)
            threshold = min(threshold, adaptive)
    if abs(bar_return) > threshold:
        return {'bar_return': bar_return, 'threshold_used': threshold}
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
            if side == 'long' and analysis['arah'] == -1:
                actions.append({'symbol': sym, 'side': side, 'reason': 'flip_bearish'})
            elif side == 'short' and analysis['arah'] == 1:
                actions.append({'symbol': sym, 'side': side, 'reason': 'flip_bullish'})
        except Exception:
            continue
    return actions


# ═══════════════════════════════════════════════════════════════
# EXPOSURE
# ═══════════════════════════════════════════════════════════════
def compute_total_exposure(client, state):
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
    equity = state.get('last_equity', cfg['capital_usdt'])
    if equity <= 0:
        return False, 'equity_unknown'

    try:
        positions = client.get_positions(symbol)
    except Exception:
        positions = []
    sym_exposure = sum(pos_qty_of(p) * _f(p.get('markPrice')) for p in positions
                       if pos_qty_of(p) > 0 and _f(p.get('markPrice')) > 0)

    max_sym = equity * cfg['leverage'] * cfg['max_per_symbol_exposure_pct']
    if sym_exposure + new_notional > max_sym:
        return False, f'per_symbol {sym_exposure+new_notional:.2f}>{max_sym:.2f}'

    total = compute_total_exposure(client, state)
    max_total = equity * cfg['leverage'] * cfg['max_total_exposure_pct']
    if total + new_notional > max_total:
        return False, f'global {total+new_notional:.2f}>{max_total:.2f}'

    return True, 'ok'


# ═══════════════════════════════════════════════════════════════
# PATCH #1: is_candle_stale — threshold ikut granularity
# ═══════════════════════════════════════════════════════════════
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


# ═══════════════════════════════════════════════════════════════
# RUN STEP
# ═══════════════════════════════════════════════════════════════
def run_step(client, state, cfg, dry_run):
    kind = 'dry' if dry_run else cfg['mode']
    print(f"\n{'═' * 65}")
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] STEP  "
          f"(mode={'DRY' if dry_run else cfg['mode'].upper()})")
    print(f"  Symbols: {state.get('symbols', [])} | "
          f"Halted: {state.get('halted', False)} | Paused: {state.get('paused', False)}")

    if state.get('run_kind') and state['run_kind'] != kind:
        print(f"  ⚠ State dari mode '{state['run_kind']}' → buang")
        for k in ('symbols', 'picked', 'sym_state', 'analyses',
                  'last_scan_ts', 'peak_equity'):
            state.pop(k, None)
    state['run_kind'] = kind

    if client.circuit_is_open():
        print(f"  🚨 CIRCUIT OPEN ({client.circuit_remaining():.0f}s)")
        display_positions(client)
        return state

    if state.get('paused'):
        print("  ⏸  PAUSED")
        return state

    if state.get('halted'):
        print(f"  ⏸  HALTED ({state.get('halted_reason', '?')}) — --resume")
        display_positions(client)
        return state

    # 1. EMERGENCY (patch #4: hanya owned)
    print("\n  [EMERGENCY CHECK]")
    try:
        positions_raw = client.get_positions()
    except Exception as e:
        print(f"  ⚠ get_positions gagal ({e}) — skip")
        return state

    owned = set(state.get('symbols', [])) | set(state.get('picked', []))
    held_positions = [p for p in positions_raw
                      if pos_qty_of(p) > 0 and p.get('symbol') in owned]
    ignored = [p for p in positions_raw
               if pos_qty_of(p) > 0 and p.get('symbol') not in owned]
    if ignored:
        print(f"  ℹ  Diabaikan (di luar bot): "
              f"{', '.join(p.get('symbol','?') for p in ignored[:5])}")

    flips = []
    if cfg.get('emergency_trend_flip', False):
        flips = check_emergency_trend_flip(client, held_positions)
        if flips:
            for f in flips:
                print(f"    🚨 TREND FLIP: {f['symbol']} {f['side']}")
                emergency_close(client, state, f['symbol'], dry_run)
                log_journal({'event': 'emergency_trend_flip', **f})
                telegram_alert(f"🚨 TREND FLIP {f['symbol']} {f['side']}", 'CRIT')
            # Trend flip TIDAK pernah auto-halt (hanya close posisi yang flip).
            # Halt hanya untuk max_dd / daily_dd / bar_crash bila emergency_halt_after.
    else:
        # Tetap info ringan sekali per step jika ada kandidat flip (tanpa close)
        try:
            _cand = check_emergency_trend_flip(client, held_positions)
            if _cand:
                print(f"    ℹ Trend flip terdeteksi ({len(_cand)} pos) — diabaikan "
                      f"(EMERGENCY_TREND_FLIP=false)")
        except Exception:
            pass

    flipped = {f['symbol'] for f in flips}
    for sym in sorted({p['symbol'] for p in held_positions
                       if p.get('symbol')} - flipped):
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
                    state['halted_reason'] = 'bar_crash'
                    save_state(state)
                    return state
        except Exception:
            continue

    current_positions = display_positions(client)
    risky = check_emergency_liq([p for p in current_positions
                                  if p['symbol'] in owned])
    if risky:
        for r in risky:
            print(f"    🚨 NEAR LIQ {r['symbol']} {r['side']} dist={r['liq_dist']:.2%}")
            emergency_close(client, state, r['symbol'], dry_run)
            log_journal({'event': 'emergency_near_liq',
                         'symbol': r['symbol'], 'side': r['side'],
                         'liq_dist': r['liq_dist']})
            telegram_alert(f"🚨 NEAR LIQ {r['symbol']} {r['liq_dist']:.2%}", 'CRIT')

    try:
        positions_raw = client.get_positions()
        held_positions = [p for p in positions_raw
                          if pos_qty_of(p) > 0 and p.get('symbol') in owned]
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

        if update_daily_stats(state, total_eq, cfg):
            for sym in sorted(all_managed_symbols(client, state)):
                emergency_close(client, state, sym, dry_run)
            save_state(state)
            return state

        maybe_send_daily_report(state, cfg)
        maybe_send_heartbeat(state, client, cfg)
    else:
        print("\n  ⚠ Equity tidak tersedia — DD skip")

    # 3. RESCAN
    now = time.time()
    rescan_sec = max(1, cfg['rescan_after_bars']) * granularity_to_seconds(cfg['granularity'])
    last_scan = state.get('last_scan_ts')
    need_scan = (last_scan is None) or (now - last_scan >= rescan_sec)

    if need_scan:
        print("\n  🔍 RESCAN...")
        picked, analyses, deep_reject, deep_reject_samples = screen_universe(client)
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
        active, idle = [], []
        for s in symbols:
            ss = state.get('sym_state', {}).get(s, {})
            if ss.get('has_position') or grid_is_active(ss.get('grid')):
                active.append(s)
            else:
                idle.append(s)
        prev = list(symbols)
        symbols = (active + idle)[:hard_max]
        dropped = [s for s in prev if s not in symbols]
        if dropped:
            print(f"  ⚠ Hard limit {hard_max}: keep {symbols} | drop {dropped}")

    picked_set = set(state.get('picked', symbols))
    print(f"\n  Trading {len(symbols)}: {symbols}")

    if cfg.get('scanner_only_mode'):
        print(f"\n  🔍 SCANNER ONLY — no order")
        for i, sym in enumerate(symbols, 1):
            a = state.get('analyses', {}).get(sym, {})
            atr_pct = (a.get('atr', 0) / a.get('harga', 1) * 100) if a.get('harga') else 0
            print(f"    {i:2d}. {sym:15s} mode={a.get('mode','?'):6s} "
                  f"skor={a.get('skor',0):5.1f} atr={atr_pct:5.2f}%")
        state['bar_count'] = state.get('bar_count', 0) + 1
        state['last_run'] = datetime.now().isoformat()
        save_state(state)
        return state

    # 3b. rezim pasar: cek cepat tiap step bila ada grid netral aktif
    if cfg.get('regime_enabled', True) and not need_scan:
        if any((ss.get('grid') or {}).get('mode') == 'netral'
               for ss in state.get('sym_state', {}).values()):
            update_market_regime(client, None)

    # 4. PER SIMBOL
    for symbol in symbols:
        sym_state = state.setdefault('sym_state', {}).setdefault(symbol, {})
        try:
            inst = client.get_instrument(symbol)
            if not inst:
                print(f"\n  ── {symbol} ── instrumen tidak ada")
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
                print(f"    ⚠ candle stale — skip entry")
                continue
            analysis = analyze_token(candles)

            print(f"    mode={analysis['mode']} label={analysis['label']} "
                  f"adx={analysis['adx']:.1f} skor={analysis['skor']}")
            if analysis.get('range_reject'):
                print(f"    ℹ range_reject={analysis['range_reject']}")

            # Status ringkas grid & posisi (selalu tampil jika ada)
            g_stat = sym_state.get('grid')
            if g_stat:
                n_buy_o = sum(1 for l in g_stat.get('buy_levels', []) if l.get('order_id') and not l.get('filled'))
                n_sell_o = sum(1 for l in g_stat.get('sell_levels', []) if l.get('order_id') and not l.get('filled'))
                n_buy_f = sum(1 for l in g_stat.get('buy_levels', []) if l.get('filled'))
                n_sell_f = sum(1 for l in g_stat.get('sell_levels', []) if l.get('filled'))
                n_tp = len(g_stat.get('tp_levels') or [])
                inv = grid_inventory_value(g_stat)
                rng = ''
                if g_stat.get('range_low') is not None and g_stat.get('range_high') is not None:
                    rng = f" range={g_stat['range_low']:.6g}..{g_stat['range_high']:.6g}"
                print(f"    grid={g_stat.get('mode')} open={n_buy_o}B/{n_sell_o}S "
                      f"filled={n_buy_f}B/{n_sell_f}S tp={n_tp} inv=${inv:.2f} "
                      f"cyc={g_stat.get('cycles_completed',0)} pnl=${g_stat.get('total_pnl',0):+.4f}{rng}")
            if sym_state.get('has_position'):
                print(f"    📍 has_position=True")

            # v4.1: stop otomatis (gejolak / tren berbalik / pasar tak sideway / TP-SL)
            g_pre = sym_state.get('grid')
            if g_pre and (grid_is_active(g_pre) or sym_state.get('has_position')):
                stop_reason = check_grid_stop(client, symbol, sym_state, g_pre,
                                              analysis, candles, cfg)
                if stop_reason:
                    stop_grid(client, state, symbol, dry_run, stop_reason)
                    continue

            # v4 fitur 5: breakout keluar rentang → close HANYA simbol ini
            # (bukan emergency_close massal ke semua pair)
            g_active = sym_state.get('grid')
            if g_active and cfg.get('use_range_grid', True):
                br = is_range_breakout(analysis['harga'], g_active, analysis.get('atr'), cfg)
                # v5.1: grid yang di-PAUSE lanjut otomatis begitu harga kembali ke range
                if (not br and g_active.get('paused')
                        and g_active['range_low'] <= analysis['harga'] <= g_active['range_high']):
                    g_active['paused'] = False
                    print(f"    ▶️  Harga kembali ke range — grid {symbol} dilanjutkan")
                    log_journal({'event': 'grid_resume', 'symbol': symbol})
                if br and cfg.get('breakout_action', 'pause') != 'close':
                    # PAUSE (seperti Bitget): stop order baru, batalkan entry pending,
                    # posisi + TP yang sudah ada tetap jalan.
                    if not g_active.get('paused'):
                        print(f"    ⏸  RANGE BREAKOUT ({br}) — PAUSE {symbol} "
                              f"| px={analysis['harga']:.6g} "
                              f"range={g_active.get('range_low'):.6g}..{g_active.get('range_high'):.6g}")
                        pend = []
                        for _k, _lv in _entry_lists(g_active):
                            for _l in _lv:
                                if _l.get('order_id') and not _l.get('filled'):
                                    pend.append(_l['order_id'])
                                    _l.update(order_id=None, client_oid=None, miss=0)
                        if pend and not dry_run:
                            client.cancel_orders(symbol, pend)
                        g_active['paused'] = True
                        log_journal({'event': 'range_breakout_pause', 'symbol': symbol,
                                     'dir': br, 'harga': analysis['harga'],
                                     'cancelled': len(pend)})
                        telegram_alert(f"⏸ RANGE BREAKOUT {symbol} {br} — pause "
                                       f"(posisi ditahan, {len(pend)} limit dibatalkan)", 'WARN')
                    else:
                        print(f"    ⏸  paused ({br}) — menunggu harga kembali ke range")
                    if not grid_is_active(g_active) and not sym_state.get('has_position'):
                        sym_state['grid'] = None
                        sym_state['grid_mode'] = None
                    continue
                if br:
                    atr_b = analysis.get('atr') or g_active.get('atr') or 0
                    print(f"    🚨 RANGE BREAKOUT ({br}) — close {symbol} only "
                          f"| px={analysis['harga']:.6g} "
                          f"range={g_active.get('range_low')}..{g_active.get('range_high')} "
                          f"buf={cfg.get('breakout_buffer_atr', 0.5)}×ATR")
                    emergency_close(client, state, symbol, dry_run)
                    log_journal({
                        'event': 'range_breakout',
                        'symbol': symbol,
                        'dir': br,
                        'harga': analysis['harga'],
                        'atr': atr_b,
                        'range_low': g_active.get('range_low'),
                        'range_high': g_active.get('range_high'),
                        'mid': g_active.get('mid'),
                        'spacing': g_active.get('spacing'),
                        'n_grids': g_active.get('n_grids'),
                        'mode': g_active.get('mode'),
                        'cycles': g_active.get('cycles_completed'),
                        'pnl': g_active.get('total_pnl'),
                        'scope': 'per_symbol',
                    })
                    telegram_alert(
                        f"🚨 RANGE BREAKOUT {symbol} {br}\n"
                        f"px={analysis['harga']:.6g} "
                        f"range={g_active.get('range_low')}..{g_active.get('range_high')}",
                        'WARN')
                    # opsional: halt global hanya jika BREAKOUT_HALT_BOT=true
                    if cfg.get('breakout_halt_bot'):
                        state['halted'] = True
                        state['halted_reason'] = f'range_breakout_{symbol}'
                        save_state(state)
                        return state
                    continue
                # v4.1: umur grid — hanya jika flat; re-plan dengan range 24 jam baru
                if (grid_age_sec(g_active) > cfg['grid_max_age_hours'] * 3600
                        and not grid_has_inventory(g_active)
                        and not sym_state.get('has_position')):
                    print(f"    ⌛ Grid > {cfg['grid_max_age_hours']:g} jam & flat — re-plan")
                    if not dry_run:
                        client.cancel_all(symbol)
                    sym_state['grid'] = None
                    sym_state['grid_mode'] = None
                    log_journal({'event': 'grid_age_expired', 'symbol': symbol})
                    g_active = None
                # (stale cancel kini no-op untuk range grid)
                if g_active:
                  cancel_stale_grid_limits(
                    client, symbol, g_active, analysis['harga'],
                    analysis.get('atr') or g_active.get('atr') or 0,
                    dry_run=dry_run, cfg=cfg)

            g_check = sym_state.get('grid')
            if not (g_check and grid_has_inventory(g_check)):
                sym_state = update_trailing_stop(client, symbol, analysis, sym_state,
                                                 cfg, inst, dry_run)
            else:
                try:
                    positions = client.get_positions(symbol)
                    sym_state['has_position'] = any(pos_qty_of(p) > 0 for p in positions)
                except Exception:
                    pass

            if sym_state.get('grid') and not grid_is_active(sym_state['grid']):
                print("    🧹 Grid kosong — bersihkan")
                sym_state['grid'] = None
                sym_state['grid_mode'] = None

            # v5.1: GRID BEKU — selama grid aktif, tidak ada cek filter/layak/mode.
            # Level yang kena TP dipasang ulang selama harga masih di dalam range.
            g_live = sym_state.get('grid')
            if g_live and grid_is_active(g_live):
                if g_live.get('paused'):
                    print("    ⏸  grid paused — tidak ada order baru")
                elif dry_run:
                    print(f"    ⏭  Grid {g_live.get('mode')} aktif (dry)")
                else:
                    replenish_grid(client, symbol, sym_state, analysis, cfg, inst, dry_run)
                    print(f"    ⏭  Grid {g_live.get('mode')} berjalan (beku, replenish aktif)")
                continue

            if symbol not in picked_set:
                g_old = sym_state.get('grid')
                # v4: HOLD_GRID_ON_RESCAN — jangan cabut grid aktif hanya karena ranking
                hold = cfg.get('hold_grid_on_rescan', True)
                if g_old and hold and (grid_has_inventory(g_old) or grid_is_active(g_old)
                                       or sym_state.get('has_position')):
                    print("    ↘ di luar scan — HOLD grid aktif (no new entry)")
                    continue
                if g_old and not grid_has_inventory(g_old) and not sym_state.get('has_position'):
                    print("    ↘ di luar scan & flat — cancel sisa")
                    if not dry_run:
                        client.cancel_all(symbol)
                    sym_state['grid'] = None
                    sym_state['grid_mode'] = None
                else:
                    print("    ↘ di luar scan — no new entry")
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
                        print(f"    ⏭  Grid {new_mode} aktif (dry)")
                    else:
                        replenish_grid(client, symbol, sym_state, analysis, cfg, inst, dry_run)
                        print(f"    ⏭  Grid {new_mode} aktif")
                    continue

                if grid_has_inventory(grid) or sym_state.get('has_position'):
                    print(f"    ⏭  Mode {sym_state.get('grid_mode')}→{new_mode} "
                          f"tapi ada posisi — tunggu")
                    continue

                print(f"    🔄 Mode {sym_state.get('grid_mode')}→{new_mode}")
                if not dry_run:
                    client.cancel_all(symbol)
                sym_state['grid'] = None

            n_levels = len(analysis['grid'])
            if cfg.get('sizing_mode', 'budget') == 'legacy':
                total_new = (cfg['capital_usdt'] * cfg['qty_per_grid_pct']
                             * cfg['leverage'] * n_levels)
            else:
                total_new = grid_budget_notional(cfg)
            allowed, reason = check_exposure_limits(client, state, symbol, total_new, cfg)
            if not allowed:
                print(f"    ⛔ Exposure: {reason}")
                continue

            # Patch #3: set_margin_mode DIHAPUS

            try:
                lev_ex = safe_exchange_leverage(analysis.get('range_plan'),
                                                analysis['harga'],
                                                analysis.get('atr') or 0, cfg)
                if lev_ex < cfg['leverage']:
                    print(f"    ⚙ leverage exchange {cfg['leverage']}x → {lev_ex}x "
                          f"(jarak likuidasi vs range)")
                client.set_leverage(symbol, lev_ex)
                analysis['lev_ex'] = lev_ex
            except Exception as e:
                print(f"    ❌ set_leverage gagal: {e} — skip simbol ini")
                log_journal({'event': 'leverage_fail', 'symbol': symbol, 'error': str(e)})
                continue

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
                print("    ⚠ 0 order — retry next cycle")

        except Exception as e:
            print(f"  ❌ {symbol}: {e}")
            log_journal({'event': 'symbol_error', 'symbol': symbol, 'error': str(e)})
        finally:
            state['sym_state'][symbol] = sym_state

    keep = []
    for s in state.get('symbols', []):
        ss = state['sym_state'].get(s, {})
        if s in picked_set or grid_is_active(ss.get('grid')) or ss.get('has_position'):
            keep.append(s)
        else:
            state['sym_state'].pop(s, None)
    state['symbols'] = keep

    # Session counters: akumulasi per simbol, TIDAK hilang saat grid di-reset
    total_cycles = 0
    total_pnl = 0.0
    for sym, ss in state.get('sym_state', {}).items():
        sc = int(ss.get('session_cycles') or 0)
        sp = float(ss.get('session_pnl') or 0.0)
        # fallback: grid masih aktif membawa angka
        g = ss.get('grid') or {}
        if sc == 0 and g.get('cycles_completed'):
            sc = int(g.get('cycles_completed') or 0)
            ss['session_cycles'] = sc
        if sp == 0.0 and g.get('total_pnl'):
            sp = float(g.get('total_pnl') or 0.0)
            ss['session_pnl'] = sp
        total_cycles += sc
        total_pnl += sp

    state['session_cycles'] = total_cycles
    state['session_pnl'] = round(total_pnl, 4)
    # total_* = alias session (kompatibel log/telegram lama)
    state['total_cycles'] = total_cycles
    state['total_pnl'] = round(total_pnl, 4)
    state['bar_count'] = state.get('bar_count', 0) + 1
    state['last_run'] = datetime.now().isoformat()
    save_state(state)

    print(f"\n  Summary: {total_cycles} cycles | PnL ${total_pnl:+.4f} (session)")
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
    global _shutdown_client, _shutdown_state, _shutdown_dry_run
    if not _shutdown_state or not _shutdown_client:
        return
    print("\n  🔄 Shutdown handler...")
    telegram_alert("⏹ Bot stopping", 'INFO')
    if CFG['flatten_on_shutdown'] and not _shutdown_dry_run:
        print("  🧹 FLATTEN_ON_SHUTDOWN")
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
    print(f"  Granularity: {cfg['granularity']} | Bars: {cfg['candle_limit']}")
    print(f"  Leverage: {cfg['leverage']}x | Modal: {cfg['capital_usdt']} USDT")
    print(f"  Grid klasik: range 24h | min_grids={cfg.get('min_grids')} "
          f"max_grids={cfg.get('max_grids')} | "
          f"max_open_entries={cfg.get('max_open_entries')} (0=semua level)")
    print(f"  Margin mode: {cfg['margin_mode']} (manual, bot tidak set)")

    if cfg['margin_mode'] == 'crossed':
        print("  ⚠ CROSSED: satu rugi bisa likuidasi semua. Set isolated manual di Bitget.")
    else:
        print("  ✅ Isolated (set manual di Bitget UI)")

    print(f"  Max symbols: {cfg['screener_max_symbols']} (hard max {cfg['hard_max_symbols']})")
    print(f"  ATR% filter: {cfg['min_atr_pct']:.2%} .. {cfg['max_atr_pct']:.2%}")
    print(f"  ADX: trend≥{cfg['adx_trend_min']} sideways<{cfg['adx_sideways_max']}")
    print(f"  Volume min: ${cfg['penyaring_vol_min_usdt']/1e6:.2f}M")
    print(f"  Daily DD: {cfg['daily_dd_limit']:.2%} | Max DD: {cfg['max_total_dd']:.2%}")
    print(f"  Exposure: total≤{cfg['max_total_exposure_pct']:.0%} per-sym≤{cfg['max_per_symbol_exposure_pct']:.0%}")
    print(f"  Circuit: {cfg['circuit_threshold']} err → {cfg['circuit_cooldown_sec']:.0f}s")
    print(f"  Rate: {cfg['rate_limit_per_sec']}/s, {cfg['rate_limit_per_min']}/min")
    print(f"  SL/TP exchange: {'ON' if cfg['exchange_sl'] else 'OFF'}/"
          f"{'ON' if cfg['exchange_tp'] else 'OFF'} "
          f"(env EXCHANGE_SL={_env('EXCHANGE_SL', default='(default)')} "
          f"EXCHANGE_TP={_env('EXCHANGE_TP', default='(default)')})")
    print(f"  Heartbeat: {cfg['heartbeat_interval_sec']}s")
    print(f"  Scan telegram: {'ON' if cfg['send_scan_telegram'] else 'OFF'}")

    ok = True
    try:
        bal = client.get_balance()
        print(f"\n  Equity: {bal}")
        if not bal.get('USDT'):
            print("  ⚠ equity tidak terbaca")
    except Exception as e:
        print(f"  ❌ balance: {e}")
        ok = False

    try:
        offset = client._get_server_offset_ms()
        print(f"  Server offset: {offset:+d} ms")
        if abs(offset) > 5000:
            print(f"  ⚠ Offset > 5s — kemungkinan error 40008")
    except Exception as e:
        print(f"  ⚠ offset: {e}")

    try:
        hm = client.hold_mode(force=True)
        print(f"  Hold mode: {hm} → {'HEDGE' if client.is_hedge() else 'ONE-WAY'}")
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
        print(f"  Positions: {sum(1 for p in pos if pos_qty_of(p) > 0)}")
    except Exception as e:
        print(f"  ❌ positions: {e}")
        ok = False

    rt = (cfg['maker_bps'] + cfg['taker_bps'] + 2 * cfg['slippage_bps']) / 10_000
    print(f"\n  Fee roundtrip: {rt:.4%}")
    print(f"  Config MIN_ATR_PCT: {cfg['min_atr_pct']:.4%}")
    if cfg['min_atr_pct'] < rt * 2:
        print(f"  ⚠ MIN_ATR_PCT < 2× fee — cycle bisa rugi")

    print(f"  Telegram: {'configured' if (cfg['telegram_token'] and cfg['telegram_chat_id']) else 'NOT configured'}")
    print(f"\n  {'✅ CONNECTION OK' if ok else '❌ ADA MASALAH'}")
    return ok


# ═══════════════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════════════
def main():
    global _shutdown_state, _shutdown_client, _shutdown_dry_run, _shutdown_requested

    p = argparse.ArgumentParser()
    p.add_argument('--test', action='store_true')
    p.add_argument('--test-telegram', action='store_true')
    p.add_argument('--diagnose', action='store_true')
    p.add_argument('--replay', nargs='?', const='', default=None)
    p.add_argument('--backtest', nargs='?', const='', default=None,
                   help='Backtest range grid: --backtest BTCUSDT atau BTCUSDT,ETHUSDT')
    p.add_argument('--backtest-multi', action='store_true',
                   help='Backtest top screener / state symbols')
    p.add_argument('--top', type=int, default=None,
                   help='Jumlah simbol untuk --backtest-multi (default HARD_MAX_SYMBOLS)')
    p.add_argument('--bars', type=int, default=None,
                   help='Jumlah candle untuk --backtest (default candle_limit, max 1000)')
    p.add_argument('--no-csv', action='store_true',
                   help='Jangan export CSV saat backtest')
    p.add_argument('--scan', action='store_true')
    p.add_argument('--scan-full', action='store_true')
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
    elif args.dry_run:
        dry_run = True
        print(f"MODE: DRY-RUN (mode={CFG['mode']})")
    else:
        # Ikuti MODE di .env: demo/live = order nyata; tanpa flag = dry-run aman
        if CFG['mode'] in ('demo', 'live') and (args.close_all or args.once or args.loop):
            dry_run = False
            print(f"MODE: {CFG['mode'].upper()} (dari .env)")
        else:
            dry_run = True
            print(f"MODE: DRY-RUN (mode={CFG['mode']}) — tambah --demo untuk order nyata")

    if args.test_telegram:
        sys.exit(0 if telegram_test() else 1)

    if args.reset:
        kinds = [explicit] if explicit else list(STATE_KINDS)
        removed = []
        for k in kinds:
            for suffix in ('.json', '.json.bak', '.json.tmp'):
                f = Path(f'bot_state_{k}{suffix}')
                if f.exists():
                    f.unlink()
                    removed.append(f.name)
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

    if args.diagnose:
        cmd_diagnose(client)
        sys.exit(0)

    if args.replay is not None:
        use_state_file(control_kind)
        cmd_replay(client, args.replay or None)
        sys.exit(0)

    if args.backtest_multi:
        cmd_backtest_multi(
            client, symbols=None, bars=args.bars, top_n=args.top,
            export_csv=not args.no_csv)
        sys.exit(0)

    if args.backtest is not None:
        raw = (args.backtest or '').strip()
        if not raw:
            print("❌ Pakai:")
            print("   python Bot-Tree.py --backtest BTCUSDT [--bars 800]")
            print("   python Bot-Tree.py --backtest BTCUSDT,ETHUSDT,SOLUSDT")
            print("   python Bot-Tree.py --backtest-multi [--top 5]")
            sys.exit(1)
        parts = [s.strip() for s in raw.replace(';', ',').split(',') if s.strip()]
        if len(parts) == 1:
            cmd_backtest(client, parts[0], bars=args.bars,
                         export_csv=not args.no_csv)
        else:
            cmd_backtest_multi(client, symbols=parts, bars=args.bars,
                              top_n=args.top or len(parts),
                              export_csv=not args.no_csv)
        sys.exit(0)

    if args.scan:
        picked, _, _, _ = screen_universe(client)
        sys.exit(0 if picked else 1)

    if args.scan_full:
        scan_full_report(client)
        sys.exit(0)

    if args.status:
        use_state_file(control_kind)
        print(f"(state: {STATE_FILE.name})")
        print(json.dumps(load_state(), indent=2, default=str))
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
        client.circuit_open_until = 0.0
        save_state(st)
        print(f"▶️  RESUMED ({STATE_FILE.name})")
        sys.exit(0)

    use_state_file(run_kind)

    if args.close_all:
        # State file harus sesuai mode nyata (demo/live), bukan dry
        use_state_file(CFG['mode'] if not dry_run else run_kind)
        st = load_state()
        # Ambil SEMUA posisi di akun + order terbuka + state
        try:
            live_pos = [p for p in client.get_positions() if pos_qty_of(p) > 0]
        except Exception as e:
            print(f"  ⚠ get_positions: {e}")
            live_pos = []
        syms = sorted(set(all_managed_symbols(client, st, positions=live_pos, with_orders=True))
                      | {p.get('symbol') for p in live_pos if p.get('symbol')})
        print(f"  Menutup {len(syms)} simbol ({'DRY' if dry_run else CFG['mode'].upper()}): {syms}")
        if live_pos:
            print(f"  Posisi di exchange: "
                  + ', '.join(f"{p.get('symbol')} {pos_side_of(p)} {pos_qty_of(p)}" for p in live_pos[:12]))
        for sym in syms:
            emergency_close(client, st, sym, dry_run)
        # Pastikan sisa posisi exchange juga ditutup
        if not dry_run:
            try:
                still = [p for p in client.get_positions() if pos_qty_of(p) > 0]
                for p in still:
                    sym = p.get('symbol')
                    side = pos_side_of(p)
                    if not sym or not side:
                        continue
                    print(f"  🔴 residual close {sym} {side}")
                    try:
                        client.close_position(sym, side)
                    except Exception as e:
                        print(f"    ⚠ {e}")
            except Exception as e:
                print(f"  ⚠ residual check: {e}")
        st['symbols'] = []
        st['picked'] = []
        save_state(st)
        print("✅ done — posisi ditutup di " + (CFG['mode'] if not dry_run else "DRY-RUN"))
        if dry_run:
            print("   ℹ Untuk tutup demo nyata: python Bot-Tree_v3.4.py --close-all --demo")
            print("     atau set MODE=demo di .env lalu: python Bot-Tree_v3.4.py --close-all")
        sys.exit(0)

    state = load_state()

    if args.once:
        if CFG['startup_reconcile'] and not state.get('reconciled'):
            state = startup_reconciliation(client, state, CFG)
            save_state(state)
            if state.get('halted'):
                print("⏸  Halted setelah reconciliation")
                sys.exit(1)
        run_step(client, state, CFG, dry_run)
        print("\n✅ Selesai (--once)")

    elif args.loop:
        print(f"\n🔁 Loop {CFG['poll_interval_sec']}s (Ctrl+C stop)")

        signal.signal(signal.SIGINT, _handle_signal)
        signal.signal(signal.SIGTERM, _handle_signal)

        if CFG['startup_reconcile'] and not state.get('reconciled'):
            state = startup_reconciliation(client, state, CFG)
            save_state(state)
            if state.get('halted'):
                print(f"⏸  Halted: {state.get('halted_reason')}")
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
                    # Auto-stop hanya untuk kill-switch keras (DD).
                    # Trend-flip / bar-crash tidak menghentikan loop kecuali
                    # emergency_halt_after=true dan reason bar_crash/max_dd.
                    if state.get('halted'):
                        reason = str(state.get('halted_reason') or '')
                        if reason in ('max_dd', 'daily_dd') or reason.startswith('daily_dd'):
                            print(f"⏹  Stop loop — {reason}")
                            break
                        # Alasan lain: tetap hidup, user bisa --resume; beri jeda
                        print(f"  ⏸ Halted ({reason}) — loop tetap jalan, "
                              f"step dilewati. --resume untuk clear.")
                except Exception as e:
                    print(f"  ❌ error: {e}")
                    log_journal({'event': 'loop_error', 'error': str(e)})
                    telegram_alert(f"❌ Loop error: {e}", 'WARN')

                for _ in range(CFG['poll_interval_sec']):
                    if _shutdown_requested:
                        break
                    time.sleep(1)
        except KeyboardInterrupt:
            _shutdown_requested = True

        graceful_shutdown()
    else:
        p.error('Pilih: --test / --test-telegram / --diagnose / --replay / '
                '--backtest SYMBOL / --backtest-multi / --scan / --scan-full / '
                '--once / --loop / --status / --pause / --resume / --close-all / --reset')


if __name__ == '__main__':
    main()
