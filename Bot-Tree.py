"""
============================================================
BOT-TREE v5.2 — Long/Short Martingale Grid berbasis Rezim HTF (Bitget USDT-M, UTA v3)
============================================================
Arah     : ditentukan REZIM timeframe tinggi (default 1h: EMA50/EMA200 + ADX).
           bullish kuat → hanya LONG (grid BUY di bawah harga),
           bearish kuat → hanya SHORT (grid SELL di atas harga),
           selain itu (netral/ragu) → TIDAK TRADE. Tidak ada jalur netral → short.
Strategi : grid martingale satu arah (all-buy ATAU all-sell), 2–4 order per basket.
           1 basket = 1 TP gabungan (dari harga rata-rata) + 1 SL basket
           di luar level terakhir. Ukuran order dihitung dari batas risiko,
           jadi kerugian maksimum 1 basket SUDAH DIKETAHUI sebelum entry.
Pengaman : tidak pernah menutup posisi karena perubahan tren kecil.
           Tren/gejolak hanya membatalkan order yang BELUM terisi dan
           menahan entry baru. Penutupan paksa hanya untuk: SL basket,
           dekat likuidasi, kill-switch drawdown, dan (opsional, default mati)
           SOFT_EXIT saat rezim HTF berbalik.
Indikator: hanya memakai candle yang SUDAH TUTUP (tidak repaint).
Entry    : ENTRY_MODE = limit_far | limit_near | market | hybrid (default).
           hybrid = level-1 limit post-only tipis (fee maker); bila belum terisi
           setelah ENTRY_CHASE_SEC detik → batalkan, kirim market dengan batas
           slippage. Level 2..N selalu limit (maker).

Perintah:
  python Bot-Tree.py --test                # cek koneksi & konfigurasi
  python Bot-Tree.py --test-order BTCUSDT  # pasang+batalkan order jauh (uji format order)
  python Bot-Tree.py --scan                # lihat kandidat & alasan lolos/gagal
  python Bot-Tree.py --once --dry-run      # 1 siklus tanpa order
  python Bot-Tree.py --loop --demo         # jalan di Bitget Demo
  python Bot-Tree.py --loop --live         # LIVE (butuh CONFIRM_LIVE=yes di .env)
  python Bot-Tree.py --status | --stats | --pause | --resume
  python Bot-Tree.py --close-all [--demo|--live] [--everything]
  python Bot-Tree.py --reset
Backtest multi-aset: python backtest_tree.py --help
"""
import argparse
import atexit
import base64
import hashlib
import hmac
import json
import math
import os
import random
import shutil
import signal
import statistics
import sys
import threading
import time
from bisect import bisect_right
from datetime import datetime
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests

VERSION = '5.3'

# ═══════════════════════════════════════════════════════════════
# LOAD .env
# ═══════════════════════════════════════════════════════════════
_ENV = Path(__file__).resolve().parent / '.env'
if not _ENV.exists():
    _ENV = Path('.env')
if _ENV.exists():
    for _line in _ENV.read_text(encoding='utf-8').splitlines():
        _line = _line.strip()
        if not _line or _line.startswith('#') or '=' not in _line:
            continue
        _k, _v = _line.split('=', 1)
        _k = _k.strip()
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
        return int(float(_env(name, default=str(default))))
    except (TypeError, ValueError):
        return int(default)


def _envb(name, default):
    v = str(_env(name, default='true' if default else 'false')).lower()
    return v in ('1', 'true', 'yes', 'on')


def _envlist(name):
    return [s.strip().upper() for s in str(_env(name, default='')).split(',') if s.strip()]


# ═══════════════════════════════════════════════════════════════
# CONFIG — semua pengaturan trading ada di sini (bisa di-override via .env)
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
    'api_key': _K, 'secret': _S, 'passphrase': _P,
    'hold_mode_override': _env('HOLD_MODE', default='').lower(),
    'confirm_live': _env('CONFIRM_LIVE', default='').lower() == 'yes',

    # ── akun ──
    'capital_usdt': _envf('MODAL', 40),
    'leverage': _envi('LEVERAGE', 10),
    'margin_mode': _env('MARGIN_MODE', default='isolated').lower(),
    'usable_pct': _envf('USABLE_PCT', 0.70),
           # maks dana (margin) yang dipakai semua basket
    'max_symbols': _envi('MAX_SYMBOLS', 2),
           # basket aktif bersamaan

    # ── biaya ──
    'maker_bps': _envf('MAKER_BPS', 2),
    'taker_bps': _envf('TAKER_BPS', 6),
    'slippage_bps': _envf('SLIPPAGE_BPS', 3),

    # ── timeframe & loop ──
    'granularity': _env('GRANULARITY', default='15m'),
    'candle_limit': _envi('CANDLE_LIMIT', 500),
    'poll_interval_sec': _envi('POLL_INTERVAL', 20),
    'rescan_after_bars': _envi('RESCAN_AFTER_BARS', 2),

    # ── screener ──
    'min_vol24_usdt': _envf('MIN_VOL24_USDT', 1_000_000),
    'max_spread_bps': _envf('MAX_SPREAD_BPS', 5),
    'min_atr_pct': _envf('MIN_ATR_PCT', 0.0016),
    'max_atr_pct': _envf('MAX_ATR_PCT', 0.02),
    'top_volume': _envi('TOP_VOLUME', 25),
    'blacklist': _envlist('SCREENER_BLACKLIST'),
    'watchlist': _envlist('WATCHLIST'),
    'exclude_rwa': _envb('EXCLUDE_RWA', True),
    'scanner_only': _envb('SCANNER_ONLY_MODE', False),

    # ── indikator ──
    'pivot_w': _envi('STRUCT_PIVOT_W', 4),
    'ema_fast': _envi('EMA_FAST', 20),
    'ema_slow': _envi('EMA_SLOW', 50),
    'atr_period': _envi('ATR_PERIOD', 14),
    'adx_period': _envi('ADX_PERIOD', 14),
    'rsi_period': _envi('RSI_PERIOD', 14),

    # ── rezim timeframe tinggi (penentu arah) ──
    'regime_tf': _env('REGIME_TF', default='1h'),
           # 1h | 4h (harus > GRANULARITY)
    'regime_ema_fast': _envi('REGIME_EMA_FAST', 50),
    'regime_ema_slow': _envi('REGIME_EMA_SLOW', 200),
    'regime_adx_min': _envf('REGIME_ADX_MIN', 22),
    'regime_confirm_bars': _envi('REGIME_CONFIRM_BARS', 2),
           # kondisi rezim harus bertahan segini bar HTF berturut-turut
    'regime_candle_limit': _envi('REGIME_CANDLE_LIMIT', 500),

    # ── filter masuk (long & short, cermin) ──
    'adx_trend_min': _envf('ADX_TREND_MIN', 22),
    'rsi_min_short': _envf('RSI_MIN_SHORT', 38),
           # jangan short saat sudah oversold
    'rsi_max_long': _envf('RSI_MAX_LONG', 62),
           # jangan long saat sudah overbought (cermin RSI_MIN_SHORT)
    'ext_below_ema_atr': _envf('EXT_BELOW_EMA_ATR', 1.0),
           # short: tolak bila harga sudah sejauh ini di bawah EMA cepat
    'ext_above_ema_atr': _envf('EXT_ABOVE_EMA_ATR', 1.0),
           # long: tolak bila harga sudah sejauh ini di atas EMA cepat
    'pump_lookback': _envi('PUMP_LOOKBACK', 4),
    'pump_atr': _envf('PUMP_ATR', 4.0),
    'atr_spike_mult': _envf('ATR_SPIKE_MULT', 2.5),
    'min_score': _envf('SCORE_MIN', 40),

    # ── strategi entry ──
    'strategy': _env('STRATEGY', default='martingale').strip().lower(),   # martingale | fixed | single | custom
    'grid_weights': _envlist('GRID_WEIGHTS'),     # custom: rasio ukuran per level, mis. 1,1,2
    'grid_steps': _envlist('GRID_STEPS'),         # custom (opsional): jarak antar level dalam ATR, mis. 1,1.5
    'grid_orders': _envi('GRID_ORDERS', 3),
           # 2..4
    'grid_mult': _envf('GRID_MULT', 1.5),
           # pengali ukuran order berikutnya
    'grid_spacing_atr': _envf('GRID_SPACING_ATR', 1.0),
    'grid_first_offset_atr': _envf('GRID_FIRST_OFFSET_ATR', 0.25),
    'tp_atr_mult': _envf('TP_ATR_MULT', 0.8),
           # jarak TP dari harga rata-rata
    'tp_min_net_pct': _envf('TP_MIN_NET_PCT', 0.0010),
           # laba bersih minimum di atas biaya
    'sl_buffer_atr': _envf('SL_BUFFER_ATR', 1.5),
           # SL = level terakhir + buffer
    'risk_pct': _envf('RISK_PCT', 0.05),
           # rugi maks 1 basket (% equity) bila SL kena
    'sl_liq_ratio': _envf('SL_LIQ_RATIO', 0.60),
           # SL harus < 60% jarak ke likuidasi
    'entry_ttl_bars': _envi('ENTRY_TTL_BARS', 8),
           # basket belum terisi → batal
    'entry_drift_atr': _envf('ENTRY_DRIFT_ATR', 2.5),
           # harga turun jauh dari level-1 → batal
    'be_after_bars': _envi('BE_AFTER_BARS', 12),
           # setelah ini TP digeser ke break-even
    'be_extra_pct': _envf('BE_EXTRA_PCT', 0.0003),

    # ── mode entry level-1 ──
    'entry_mode': _env('ENTRY_MODE', default='hybrid').lower(),
           # limit_far (lama: limit jauh) | limit_near | market | hybrid
    'entry_near_offset_atr': _envf('ENTRY_NEAR_OFFSET_ATR', 0.03),
           # jarak limit tipis di atas ask (satuan ATR) — mode limit_near/hybrid
    'entry_post_only': _envb('ENTRY_POST_ONLY', True),
           # limit level-1 post-only: dijamin maker, tidak pernah jadi taker
    'entry_chase_sec': _envi('ENTRY_CHASE_SEC', 60),
           # hybrid: tunggu segini lama sebelum beralih ke market
    'entry_max_slip_bps': _envf('ENTRY_MAX_SLIP_BPS', 8),
           # market hanya dikirim bila bid >= harga level-1 × (1 − nilai ini)
    'entry_stale_atr': _envf('ENTRY_STALE_ATR', 0.6),
           # harga live menyimpang dari harga sinyal > nilai ini × ATR → lewati
    'bt_maker_fill_prob': _envf('BT_MAKER_FILL_PROB', 0.6),
           # KHUSUS backtest: porsi limit tipis yang terisi maker dalam jendela chase

    # ── filter entry ketat (opsional; berlaku di bot DAN backtest) ──
    'entry_filter': _env('ENTRY_FILTER', default='normal').lower(),       # normal | strict
    'strict_adx_min': _envf('STRICT_ADX_MIN', 28),
    'strict_rsi_long_min': _envf('STRICT_RSI_LONG_MIN', 40),
    'strict_rsi_long_max': _envf('STRICT_RSI_LONG_MAX', 55),
    'strict_rsi_short_min': _envf('STRICT_RSI_SHORT_MIN', 45),
    'strict_rsi_short_max': _envf('STRICT_RSI_SHORT_MAX', 60),
    'strict_ema_gap_atr': _envf('STRICT_EMA_GAP_ATR', 0.25),             # jarak min EMA cepat-lambat
    'strict_structure': _envb('STRICT_STRUCTURE', True),                 # long: higher low, short: lower high

    # ── soft exit saat rezim HTF berbalik (TIDAK disimulasikan backtest) ──
    'soft_exit': _env('SOFT_EXIT', default='off').lower(),               # off | be | close | be_then_close
    'soft_exit_bars': _envi('SOFT_EXIT_BARS', 4),                        # be_then_close: tunggu segini bar
    'soft_exit_on_neutral': _envb('SOFT_EXIT_ON_NEUTRAL', False),        # true: rezim netral juga memicu

    # ── rekonsiliasi state vs exchange ──
    'reconcile_sec': _envi('RECONCILE_SEC', 300),                        # 0 = mati

    # ── funding rate (0 = mati) ──
    'funding_max': _envf('FUNDING_MAX', 0),          # mis. 0.0005 = 0,05% per 8 jam yang HARUS DIBAYAR arah entry

    # ── performa per simbol ──
    'symbol_perf': _envb('SYMBOL_PERF', False),
    'perf_window': _envi('PERF_WINDOW', 10),         # basket terakhir yang dinilai
    'perf_min_trades': _envi('PERF_MIN_TRADES', 5),
    'perf_low_pf': _envf('PERF_LOW_PF', 0.9),        # PF di bawah ini → prioritas terakhir
    'perf_ban_pf': _envf('PERF_BAN_PF', 0.5),        # PF di bawah ini → diblokir sementara
    'perf_ban_hours': _envf('PERF_BAN_HOURS', 24),

    # ── ukuran menurut kekuatan rezim (ADX timeframe tinggi) ──
    'regime_sizing': _envb('REGIME_SIZING', False),
    'size_min_mult': _envf('SIZE_MIN_MULT', 0.7),    # saat ADX = REGIME_ADX_MIN
    'size_max_mult': _envf('SIZE_MAX_MULT', 1.25),   # saat ADX >= SIZE_ADX_STRONG
    'size_adx_strong': _envf('SIZE_ADX_STRONG', 35),

    # ── geser SL ke break-even saat floating profit (0 = mati; TIDAK disimulasikan backtest) ──
    'be_profit_atr': _envf('BE_PROFIT_ATR', 0),      # harus < TP_ATR_MULT, mis. 0.5

    # ── pengaman ──
    'bull_confirm_bars': _envi('BULL_CONFIRM_BARS', 3),
    'shock_atr': _envf('SHOCK_ATR', 5.0),
    'shock_min_pct': _envf('SHOCK_MIN_PCT', 0.015),
    'shock_cooldown_bars': _envi('SHOCK_COOLDOWN_BARS', 4),
    'near_liq_dist': _envf('NEAR_LIQ_DIST', 0.012),
            # lantai absolut: sisa jarak ke likuidasi < 1,2%
    'near_liq_ratio': _envf('NEAR_LIQ_RATIO', 0.35),
           # atau harga sudah menempuh ~65% jarak ke likuidasi
    'allow_high_risk': _env('ALLOW_HIGH_RISK', default='').lower() == 'yes',
    'max_dd': _envf('MAX_DD', 0.20),
           # kill-switch: tutup semua + halt
    'daily_loss_limit': _envf('DAILY_LOSS_LIMIT', 0.08),
    'daily_action': _env('DAILY_ACTION', default='pause').lower(),
           # pause | close
    'sl_cooldown_bars': _envi('SL_COOLDOWN_BARS', 24),
    'tp_cooldown_bars': _envi('TP_COOLDOWN_BARS', 2),
    'max_consec_sl': _envi('MAX_CONSEC_SL', 3),
    'consec_sl_pause_bars': _envi('CONSEC_SL_PAUSE_BARS', 48),

    # ── jaringan ──
    'circuit_threshold': _envi('CIRCUIT_THRESHOLD', 5),
    'circuit_cooldown_sec': _envf('CIRCUIT_COOLDOWN_SEC', 120),
    'rate_limit_per_sec': _envi('RATE_LIMIT_PER_SEC', 10),
    'rate_limit_per_min': _envi('RATE_LIMIT_PER_MIN', 300),
    'http_max_retries': _envi('HTTP_MAX_RETRIES', 4),
    'http_backoff_base_sec': _envf('HTTP_BACKOFF_BASE_SEC', 0.5),
    'http_backoff_max_sec': _envf('HTTP_BACKOFF_MAX_SEC', 16.0),

    # ── lain-lain ──
    'heartbeat_interval_sec': _envi('HEARTBEAT_INTERVAL_SEC', 3600),
    'daily_report_hour': _envi('DAILY_REPORT_HOUR', 23),
    'flatten_on_shutdown': _envb('FLATTEN_ON_SHUTDOWN', False),
    'journal_max_size_mb': _envi('JOURNAL_MAX_SIZE_MB', 10),
    'telegram_token': _env('TELEGRAM_TOKEN', default=''),
    'telegram_chat_id': _env('TELEGRAM_CHAT_ID', default=''),
}


STRATEGIES = ('martingale', 'fixed', 'single', 'custom')


def apply_strategy(cfg):
    """Terjemahkan STRATEGY menjadi bobot ukuran + jarak level. Salah ketik = bot menolak jalan."""
    name = cfg.get('strategy', 'martingale')
    if name not in STRATEGIES:
        raise SystemExit(f"STRATEGY '{name}' tidak dikenal. Pilihan: {', '.join(STRATEGIES)}")
    try:
        weights = [float(x) for x in cfg.get('grid_weights') or []]
        steps = [float(x) for x in cfg.get('grid_steps') or []]
    except ValueError:
        raise SystemExit('GRID_WEIGHTS / GRID_STEPS harus angka dipisah koma (desimal pakai titik)')
    if name == 'custom':
        if not 1 <= len(weights) <= 4 or not all(0 < w <= 10 for w in weights):
            raise SystemExit('STRATEGY=custom butuh GRID_WEIGHTS berisi 1-4 angka (>0, maks 10)')
        if steps and (len(steps) != len(weights) - 1 or not all(0 < x <= 10 for x in steps)):
            raise SystemExit('GRID_STEPS harus berisi (jumlah level - 1) angka (>0, maks 10)')
        cfg['grid_orders'] = len(weights)
    else:
        steps = []
        if name == 'single':
            cfg['grid_orders'], cfg['grid_mult'] = 1, 1.0
        else:
            cfg['grid_orders'] = max(2, min(4, int(cfg['grid_orders'])))
            cfg['grid_mult'] = 1.0 if name == 'fixed' else max(1.0, min(3.0, float(cfg['grid_mult'])))
        weights = [cfg['grid_mult'] ** i for i in range(cfg['grid_orders'])]
    cfg['grid_weights'], cfg['grid_steps'] = weights, steps
    if cfg['grid_orders'] == 1 and cfg['tp_atr_mult'] < cfg['sl_buffer_atr']:
        print(f"⚠ Single entry: TP {cfg['tp_atr_mult']} ATR < SL {cfg['sl_buffer_atr']} ATR — "
              "butuh win rate tinggi; atur TP_ATR_MULT / SL_BUFFER_ATR")


def level_offsets(cfg, n, atr, price):
    """Jarak tiap level dari level-1 (satuan harga)."""
    floor = price * max(0.0010, 2 * fee_roundtrip_pct(cfg))
    steps = cfg.get('grid_steps') or [cfg['grid_spacing_atr']] * (n - 1)
    out = [0.0]
    for x in steps[:n - 1]:
        out.append(out[-1] + max(x * atr, floor))
    return out


def normalize_cfg(cfg):
    """Rapikan nilai config (clamp + koreksi satuan). Dipakai bot dan backtest."""
    for k in ('min_atr_pct', 'max_atr_pct'):
        if cfg[k] > 1:
                   # "0.5" maksudnya 0.5% bukan 50%
            cfg[k] = cfg[k] / 100.0
    cfg['regime_confirm_bars'] = max(1, int(cfg['regime_confirm_bars']))
    cfg['regime_ema_fast'] = max(2, int(cfg['regime_ema_fast']))
    cfg['regime_ema_slow'] = max(cfg['regime_ema_fast'] + 1, int(cfg['regime_ema_slow']))
    cfg['regime_candle_limit'] = max(cfg['regime_ema_slow'] + 100, min(1000, int(cfg['regime_candle_limit'])))
    apply_strategy(cfg)
    cfg['leverage'] = max(1, int(cfg['leverage']))
    cfg['usable_pct'] = max(0.05, min(1.0, float(cfg['usable_pct'])))
    cfg['max_symbols'] = max(1, int(cfg['max_symbols']))
    cfg['near_liq_ratio'] = max(0.05, min(0.9, float(cfg['near_liq_ratio'])))
    if cfg['margin_mode'].startswith('cross'):
        cfg['margin_mode'] = 'crossed'
    elif cfg['margin_mode'] != 'isolated':
        cfg['margin_mode'] = 'isolated'
    if cfg['entry_filter'] not in ('normal', 'strict'):
        print(f"⚠ ENTRY_FILTER '{cfg['entry_filter']}' tidak dikenal — dipakai 'normal'")
        cfg['entry_filter'] = 'normal'
    if cfg['soft_exit'] not in ('off', 'be', 'close', 'be_then_close'):
        print(f"⚠ SOFT_EXIT '{cfg['soft_exit']}' tidak dikenal — dipakai 'off'")
        cfg['soft_exit'] = 'off'
    cfg['funding_max'] = max(0.0, float(cfg['funding_max']))
    cfg['perf_min_trades'] = max(3, int(cfg['perf_min_trades']))
    cfg['perf_window'] = max(cfg['perf_min_trades'], int(cfg['perf_window']))
    cfg['size_min_mult'] = max(0.3, min(1.0, float(cfg['size_min_mult'])))
    cfg['size_max_mult'] = max(1.0, min(1.5, float(cfg['size_max_mult'])))
    cfg['be_profit_atr'] = max(0.0, float(cfg['be_profit_atr']))
    if cfg['be_profit_atr'] >= cfg['tp_atr_mult']:
        print("⚠ BE_PROFIT_ATR >= TP_ATR_MULT — SL break-even tidak akan pernah aktif sebelum TP")
    cfg['soft_exit_bars'] = max(1, int(cfg['soft_exit_bars']))
    cfg['reconcile_sec'] = max(0, int(cfg['reconcile_sec']))
    if cfg['daily_action'] not in ('pause', 'close'):
        cfg['daily_action'] = 'pause'
    if cfg['entry_mode'] not in ('limit_far', 'limit_near', 'market', 'hybrid'):
        cfg['entry_mode'] = 'hybrid'
    cfg['entry_near_offset_atr'] = max(0.0, min(0.25, float(cfg['entry_near_offset_atr'])))
    cfg['entry_chase_sec'] = max(5, int(cfg['entry_chase_sec']))
    cfg['entry_max_slip_bps'] = max(0.0, float(cfg['entry_max_slip_bps']))
    cfg['entry_stale_atr'] = max(0.1, float(cfg['entry_stale_atr']))
    cfg['bt_maker_fill_prob'] = max(0.0, min(1.0, float(cfg['bt_maker_fill_prob'])))
    return cfg


normalize_cfg(CFG)

STATE_KINDS = ('dry', 'demo', 'live')
STATE_FILE = Path('bot_state_dry.json')
JOURNAL_FILE = Path('bot_journal.jsonl')
OID_PREFIX = 'bt'
# semua clientOid milik bot diawali ini


def use_state_file(kind):
    global STATE_FILE
    STATE_FILE = Path(f'bot_state_{kind}.json')


def granularity_to_seconds(granularity):
    g = str(granularity or '5m').strip()
    if len(g) < 2:
        return 300
    try:
        val = int(g[:-1])
    except ValueError:
        return 300
    mult = {'s': 1, 'm': 60, 'h': 3600, 'H': 3600, 'd': 86400, 'D': 86400}.get(g[-1], 60)
    return val * mult


def bar_seconds(cfg=None):
    return granularity_to_seconds((cfg or CFG)['granularity'])


# ═══════════════════════════════════════════════════════════════
# RATE LIMITER, JOURNAL, TELEGRAM
# ═══════════════════════════════════════════════════════════════
class RateLimiter:
    def __init__(self, per_sec=10, per_min=300):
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


def log_journal(event):
    try:
        if JOURNAL_FILE.exists():
            size_mb = JOURNAL_FILE.stat().st_size / (1024 * 1024)
            if size_mb > CFG['journal_max_size_mb']:
                backup = JOURNAL_FILE.with_suffix(f'.{int(time.time())}.jsonl')
                JOURNAL_FILE.rename(backup)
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
        requests.post(f"https://api.telegram.org/bot{CFG['telegram_token']}/sendMessage",
                      json={'chat_id': CFG['telegram_chat_id'], 'text': f'{emoji} {msg}'},
                      timeout=10)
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
        r2 = requests.post(f"https://api.telegram.org/bot{CFG['telegram_token']}/sendMessage",
                           json={'chat_id': CFG['telegram_chat_id'],
                                 'text': f"🤖 Bot-Tree v{VERSION} test | mode {CFG['mode']}"},
                           timeout=10)
        if not r2.json().get('ok'):
            print(f"❌ Chat ID invalid: {r2.json().get('description', '?')}")
            return False
        print("✅ Pesan test terkirim")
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
    return format(Decimal(repr(float(x))).normalize(), 'f')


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


def sgn_of(side):
    """+1 untuk short (rugi bila harga NAIK), -1 untuk long (rugi bila harga TURUN)."""
    return 1 if side == 'short' else -1


def open_side_of(side):
    return 'sell' if side == 'short' else 'buy'


def close_side_of(side):
    return 'buy' if side == 'short' else 'sell'


def opp_side(side):
    return 'long' if side == 'short' else 'short'


def bside(b):
    """Arah basket. State lama (v4.1) tidak punya field 'side' → itu pasti short."""
    return (b or {}).get('side') or 'short'


def parse_candles(raw):
    out = []
    for r in raw or []:
        try:
            out.append({'t': int(r[0]), 'o': float(r[1]), 'h': float(r[2]),
                        'l': float(r[3]), 'c': float(r[4]),
                        'v': float(r[5]) if len(r) > 5 else 0.0,
                        'q': float(r[6]) if len(r) > 6 else 0.0})
        except (TypeError, ValueError, IndexError):
            continue
    return out


def new_client_oid(tag=''):
    return f"{OID_PREFIX}{tag}{int(time.time() * 1000)}{random.randint(10, 99)}"[:32]


def fee_roundtrip_pct(cfg, taker_frac=0.0):
    """Biaya pulang-pergi bila entry + TP sama-sama maker (+ buffer slippage).
    taker_frac = porsi posisi (0..1) yang masuk lewat market (fee taker, bukan maker)."""
    f = max(0.0, min(1.0, taker_frac))
    return (2 * cfg['maker_bps'] + cfg['slippage_bps']
            + f * (cfg['taker_bps'] - cfg['maker_bps'])) / 10_000.0


def sl_cost_pct(cfg):
    """Biaya tambahan ketika keluar lewat SL (taker + slippage)."""
    return (cfg['taker_bps'] + cfg['slippage_bps']) / 10_000.0


def first_offset_atr(cfg):
    """Jarak level-1 dari harga acuan (satuan ATR) sesuai mode entry."""
    m = cfg['entry_mode']
    if m == 'market':
        return 0.0
    if m in ('limit_near', 'hybrid'):
        return cfg['entry_near_offset_atr']
    return cfg['grid_first_offset_atr']


def entry_may_be_taker(cfg):
    """True bila level-1 bisa terisi sebagai taker (dipakai untuk menghitung rugi maksimum)."""
    return cfg['entry_mode'] in ('market', 'hybrid')


def _taker_frac(b, qty=None):
    q = qty if qty else (b.get('pos_qty') or 0.0)
    return min(1.0, (b.get('taker_qty') or 0.0) / q) if q > 0 else 0.0


# ═══════════════════════════════════════════════════════════════
# BITGET CLIENT (UTA v3)
# ═══════════════════════════════════════════════════════════════
class BitgetClient:
    def __init__(self, cfg):
        self.cfg = cfg
        self.demo = cfg['mode'] == 'demo'
        self.session = requests.Session()
        self.rate_limiter = RateLimiter(cfg['rate_limit_per_sec'], cfg['rate_limit_per_min'])
        self.telemetry = {'total_requests': 0, 'retry_count': 0, 'last_latency_ms': 0.0,
                          'consec_errors': 0, 'circuit_opens': 0}
        self.circuit_open_until = 0.0
        self._hold_mode = None
        self._hold_checked_at = 0.0
        self._inst_cache = {}
        self._inst_ts = 0.0
        self._time_offset_ms = 0
        self._time_offset_ts = 0.0
        self._last_request_time = 0.0

    # ── waktu server ──
    def _get_server_offset_ms(self, force=False):
        if (not force and self._time_offset_ts > 0
                and time.time() - self._time_offset_ts < 300):
            return self._time_offset_ms
        try:
            r = self.session.get(self.cfg['base_url'] + '/api/v3/public/time', timeout=5)
            server_ms = int((r.json().get('data') or {}).get('serverTime', 0))
            if server_ms > 0:
                self._time_offset_ms = server_ms - int(time.time() * 1000)
                self._time_offset_ts = time.time()
                if abs(self._time_offset_ms) > 5000:
                    print(f"    ⚠ Jam lokal selisih {self._time_offset_ms:+d} ms dari server — sinkronkan NTP")
                return self._time_offset_ms
        except Exception:
            pass
        try:
            r = self.session.head(self.cfg['base_url'], timeout=5)
            date_str = r.headers.get('Date', '')
            if date_str:
                server_ms = int(parsedate_to_datetime(date_str).timestamp() * 1000)
                self._time_offset_ms = server_ms - int(time.time() * 1000)
                self._time_offset_ts = time.time()
        except Exception:
            pass
        return self._time_offset_ms

    def now_ms(self):
        return int(time.time() * 1000) + self._get_server_offset_ms()

    # ── request inti ──
    def _sign(self, ts, method, path, query='', body=''):
        msg = ts + method.upper() + path + ('?' + query if query else '') + body
        mac = hmac.new(self.cfg['secret'].encode(), msg.encode(), hashlib.sha256)
        return base64.b64encode(mac.digest()).decode()

    def _sleep_backoff(self, attempt):
        delay = min(self.cfg['http_backoff_max_sec'],
                    self.cfg['http_backoff_base_sec'] * (2 ** attempt)) + random.uniform(0, 0.3)
        self.telemetry['retry_count'] += 1
        time.sleep(delay)

    def _open_circuit(self, reason):
        self.circuit_open_until = time.time() + self.cfg['circuit_cooldown_sec']
        self.telemetry['circuit_opens'] += 1
        print(f"    🚨 CIRCUIT OPEN ({self.cfg['circuit_cooldown_sec']:.0f}s): {reason}")
        log_journal({'event': 'circuit_open', 'reason': reason})
        telegram_alert(f"Circuit breaker: {reason}", 'CRIT')

    def circuit_is_open(self):
        return time.time() < self.circuit_open_until

    def circuit_remaining(self):
        return max(0.0, self.circuit_open_until - time.time())

    def _count_error(self, reason):
        self.telemetry['consec_errors'] += 1
        if self.telemetry['consec_errors'] >= self.cfg['circuit_threshold']:
            self._open_circuit(reason)

    def _request(self, method, path, params=None, body=None, retryable=True):
        try:
            return self._request_once(method, path, params, body, retryable)
        except RuntimeError as e:
            if 'API 40008' not in str(e):
                raise
            # timestamp kedaluwarsa: ditolak SEBELUM diproses, jadi aman diulang (termasuk order)
            self._get_server_offset_ms(force=True)
            return self._request_once(method, path, params, body, retryable)

    def _request_once(self, method, path, params=None, body=None, retryable=True):
        if self.circuit_is_open():
            raise RuntimeError(f"Circuit open ({self.circuit_remaining():.0f}s)")
        now = time.time()
        if self._last_request_time > 0 and (now - self._last_request_time) > 120:
            self._get_server_offset_ms(force=True)
                   # setelah idle / HP sleep
        self._last_request_time = now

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
                self.telemetry['last_latency_ms'] = round((time.perf_counter() - t0) * 1000, 1)
                last_exc = RuntimeError(f'Network: {e}')
                if attempt < max_retries:
                    self._sleep_backoff(attempt)
                    continue
                self._count_error('network error beruntun')
                raise last_exc
            self.telemetry['last_latency_ms'] = round((time.perf_counter() - t0) * 1000, 1)

            if r.status_code in (429, 500, 502, 503, 504):
                last_exc = RuntimeError(f'HTTP {r.status_code}')
                if attempt < max_retries:
                    self._sleep_backoff(attempt)
                    continue
                self._count_error(f'HTTP {r.status_code}')
                raise last_exc
            try:
                data = r.json()
            except ValueError:
                raise RuntimeError(f'HTTP {r.status_code}: bukan JSON')

            if r.status_code != 200 or str(data.get('code')) != '00000':
                msg = data.get('msg', r.text[:150]) if isinstance(data, dict) else r.text[:150]
                code = str(data.get('code', '?')) if isinstance(data, dict) else '?'
                transient = code in ('40014', '429', '50000', '50001')
                if transient and attempt < max_retries:
                    self._sleep_backoff(attempt)
                    continue
                if transient:
                    self._count_error(f'API {code}')
                else:
                    self.telemetry['consec_errors'] = 0
                raise RuntimeError(f'API {code}: {msg}')

            self.telemetry['consec_errors'] = 0
            return data.get('data')
        if last_exc:
            raise last_exc
        return None

    # ── market ──
    def get_instruments(self):
        return _as_list(self._request('GET', '/api/v3/market/instruments',
                                      {'category': 'USDT-FUTURES'}))

    def get_instrument(self, symbol, max_age=900):
        if not self._inst_cache or time.time() - self._inst_ts > max_age:
            self._inst_cache = {i['symbol']: i for i in self.get_instruments() if i.get('symbol')}
            self._inst_ts = time.time()
        return self._inst_cache.get(symbol)

    def get_tickers_all(self):
        return _as_list(self._request('GET', '/api/v3/market/tickers',
                                      {'category': 'USDT-FUTURES'}))

    def get_ticker(self, symbol):
        """Bid/ask/last satu simbol. None bila tidak tersedia."""
        rows = []
        try:
            rows = _as_list(self._request('GET', '/api/v3/market/tickers',
                                          {'category': 'USDT-FUTURES', 'symbol': symbol}))
        except Exception:
            rows = []
        t = next((r for r in rows if r.get('symbol') == symbol), None)
        if t is None:
            t = next((r for r in self.get_tickers_all() if r.get('symbol') == symbol), None)
        if not t:
            return None
        bid, ask, last = _f(t.get('bid1Price')), _f(t.get('ask1Price')), _f(t.get('lastPrice'))
        if min(bid, ask, last) <= 0 or ask < bid:
            return None
        return {'bid': bid, 'ask': ask, 'last': last}

    def get_funding(self, symbol):
        """Funding rate berjalan, disetarakan per 8 jam. None bila tidak terbaca. Cache 5 menit."""
        cache = self.__dict__.setdefault('_funding_cache', {})
        hit = cache.get(symbol)
        if hit and time.time() - hit[0] < 300:
            return hit[1]
        rows = _as_list(self._request('GET', '/api/v3/market/current-fund-rate', {'symbol': symbol}))
        r = next((x for x in rows if x.get('symbol') == symbol), None)
        if not r or r.get('fundingRate') in (None, ''):
            return None
        rate = _f(r.get('fundingRate')) * 8.0 / (_f(r.get('fundingRateInterval')) or 8.0)
        cache[symbol] = (time.time(), rate)
        return rate

    def get_candles(self, symbol, granularity=None, limit=None):
        """Candle terurut naik. Candle terakhir mungkin BELUM tutup — pakai closed_only()."""
        lim = min(int(limit or self.cfg['candle_limit']), 1000)
        d = _as_list(self._request('GET', '/api/v3/market/candles', {
            'category': 'USDT-FUTURES', 'symbol': symbol,
            'interval': to_interval(granularity or self.cfg['granularity']),
            'limit': str(lim)}))
        d = [r for r in d if isinstance(r, (list, tuple)) and len(r) >= 5]
        d.sort(key=lambda r: int(r[0]))
        return d

    # ── akun ──
    def hold_mode(self, force=False):
        if force or self._hold_mode is None or time.time() - self._hold_checked_at > 600:
            try:
                s = self._request('GET', '/api/v3/account/settings')
                s = s if isinstance(s, dict) else {}
                hm = str(s.get('holdMode') or s.get('posMode') or '').lower()
                if hm:
                    self._hold_mode = hm
                self._hold_checked_at = time.time()
            except Exception as e:
                if self._hold_mode is None:
                    print(f"    ⚠ hold mode gagal dibaca ({e}) — dianggap one-way")
                    self._hold_mode = 'one_way_mode'
        return self._hold_mode or 'one_way_mode'

    def is_hedge(self):
        override = self.cfg.get('hold_mode_override', '')
        if override == 'hedge':
            return True
        if override in ('one_way', 'oneway'):
            return False
        return 'hedge' in self.hold_mode()

    def get_balance(self):
        d = self._request('GET', '/api/v3/account/assets')
        d = d if isinstance(d, dict) else {}
        eq = _f(d.get('usdtEquity')) or _f(d.get('accountEquity'))
        avail = 0.0
        for a in (d.get('assets') or []):
            if isinstance(a, dict) and str(a.get('coin', '')).upper() == 'USDT':
                eq = eq or _f(a.get('equity'))
                avail = _f(a.get('available'))
        out = {}
        if eq > 0:
            out['USDT'] = eq
        if avail > 0:
            out['USDT_available'] = avail
        return out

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

    def get_history_orders(self, symbol=None, limit=100):
        params = {'category': 'USDT-FUTURES', 'limit': str(max(1, min(int(limit), 100)))}
        if symbol:
            params['symbol'] = symbol
        return _as_list(self._request('GET', '/api/v3/trade/history-orders', params))

    def get_fills(self, symbol=None, limit=100, start_ms=None):
        """Riwayat fill. Parameter symbol TIDAK dijamin dihormati endpoint ini, jadi pemanggil
        wajib menyaring per simbol sendiri (lihat basket_fill_totals)."""
        params = {'category': 'USDT-FUTURES', 'limit': str(max(1, min(int(limit), 100)))}
        if symbol:
            params['symbol'] = symbol
        if start_ms:
            try:
                return _as_list(self._request('GET', '/api/v3/trade/fills',
                                              {**params, 'startTime': str(int(start_ms))}))
            except RuntimeError as e:
                print(f"    ⚠ fills startTime ditolak ({e}) — ulang tanpa startTime")
        return _as_list(self._request('GET', '/api/v3/trade/fills', params))

    def get_unfilled_strategy_orders(self):
        return _as_list(self._request('GET', '/api/v3/trade/unfilled-strategy-orders',
                                      {'category': 'USDT-FUTURES', 'type': 'tpsl'}))

    def set_leverage(self, symbol, leverage):
        return self._request('POST', '/api/v3/account/set-leverage', body={
            'category': 'USDT-FUTURES', 'symbol': symbol, 'leverage': str(leverage)})

    # ── order ──
    def place_order(self, symbol, side, pos_side, order_type, qty, price=None,
                    reduce_only=False, client_oid=None, tif=None):
        """Hedge : side + posSide (tanpa reduceOnly). One-way: side (+ reduceOnly=yes untuk close)."""
        body = {'category': 'USDT-FUTURES', 'symbol': symbol, 'qty': fmt_num(qty),
                'side': side, 'orderType': order_type,
                'marginMode': self.cfg['margin_mode']}
        if order_type == 'limit':
            body['timeInForce'] = tif or 'gtc'
            body['price'] = fmt_num(price)
        if self.is_hedge():
            body['posSide'] = pos_side
        else:
            body['reduceOnly'] = 'yes' if reduce_only else 'no'
        if client_oid:
            body['clientOid'] = client_oid
        return self._request('POST', '/api/v3/trade/place-order', body=body, retryable=False)

    def place_position_sl(self, symbol, pos_side, stop_price, client_oid=None):
        """SL untuk SELURUH posisi (tpslMode=full), trigger mark price, eksekusi market."""
        body = {'category': 'USDT-FUTURES', 'symbol': symbol, 'type': 'tpsl',
                'tpslMode': 'full', 'posSide': pos_side,
                'stopLoss': fmt_num(stop_price), 'slTriggerBy': 'mark',
                'slOrderType': 'market', 'marginMode': self.cfg['margin_mode']}
        if client_oid:
            body['clientOid'] = client_oid
        return self._request('POST', '/api/v3/trade/place-strategy-order', body=body, retryable=False)

    def cancel_strategy_order(self, order_id):
        return self._request('POST', '/api/v3/trade/cancel-strategy-order',
                             body={'orderId': order_id}, retryable=False)

    def cancel_order(self, symbol, order_id):
        return self._request('POST', '/api/v3/trade/cancel-order', body={
            'category': 'USDT-FUTURES', 'symbol': symbol, 'orderId': order_id}, retryable=False)

    def cancel_ours(self, symbol, only_ids=None):
        """Batalkan order milik bot (clientOid berawalan 'bt') di simbol ini. Order manual tidak disentuh."""
        n = 0
        for o in self.get_open_orders(symbol):
            coid = str(o.get('clientOid') or '')
            oid = o.get('orderId')
            if not oid or not coid.startswith(OID_PREFIX):
                continue
            if only_ids is not None and oid not in only_ids and coid not in only_ids:
                continue
            try:
                self.cancel_order(symbol, oid)
                n += 1
            except RuntimeError:
                pass
        return n

    def close_position(self, symbol, pos_side):
        """Tutup seluruh posisi dengan market order. Return None bila sudah flat."""
        qty = 0.0
        for p in self.get_positions(symbol):
            if p.get('symbol') == symbol and (pos_side_of(p) == pos_side or not self.is_hedge()):
                qty = pos_qty_of(p)
                break
        if qty <= 0:
            return None
        side = 'sell' if pos_side == 'long' else 'buy'
        return self.place_order(symbol, side, pos_side, 'market', qty, reduce_only=True,
                                client_oid=new_client_oid('x'))


# ═══════════════════════════════════════════════════════════════
# INDIKATOR — dihitung SEKALI per deret candle, semuanya kausal
# (nilai di bar i hanya memakai data sampai bar i → tidak ada look-ahead)
# ═══════════════════════════════════════════════════════════════
def closed_only(candles, now_ms, bar_sec):
    """Buang candle terakhir bila belum tutup (candle yang masih berjalan = repaint)."""
    if candles and candles[-1]['t'] + bar_sec * 1000 > now_ms:
        return candles[:-1]
    return candles


def ema_arr(values, n):
    if not values:
        return []
    k = 2.0 / (n + 1)
    e = values[0]
    out = []
    for x in values:
        e = x * k + e * (1 - k)
        out.append(e)
    return out


def rma_arr(values, p):
    """Wilder smoothing. Bar awal memakai rata-rata berjalan agar tidak ada nilai kosong."""
    out, s = [], 0.0
    for i, x in enumerate(values):
        if i < p:
            s += x
            out.append(s / (i + 1))
        else:
            out.append((out[-1] * (p - 1) + x) / p)
    return out


def compute_features(candles, cfg):
    n = len(candles)
    o = [x['o'] for x in candles]
    h = [x['h'] for x in candles]
    lo = [x['l'] for x in candles]
    c = [x['c'] for x in candles]
    tr, pdm, mdm = [0.0] * n, [0.0] * n, [0.0] * n
    for i in range(n):
        if i == 0:
            tr[i] = h[i] - lo[i]
            continue
        tr[i] = max(h[i] - lo[i], abs(h[i] - c[i - 1]), abs(lo[i] - c[i - 1]))
        up, down = h[i] - h[i - 1], lo[i - 1] - lo[i]
        pdm[i] = up if (up > down and up > 0) else 0.0
        mdm[i] = down if (down > up and down > 0) else 0.0

    ap, dp = cfg['atr_period'], cfg['adx_period']
    atr = rma_arr(tr, ap)
    s_tr, s_p, s_m = rma_arr(tr, dp), rma_arr(pdm, dp), rma_arr(mdm, dp)
    pdi, mdi, dx = [0.0] * n, [0.0] * n, [0.0] * n
    for i in range(n):
        if s_tr[i] > 0:
            pdi[i] = 100.0 * s_p[i] / s_tr[i]
            mdi[i] = 100.0 * s_m[i] / s_tr[i]
        den = pdi[i] + mdi[i]
        dx[i] = 0.0 if den == 0 else 100.0 * abs(pdi[i] - mdi[i]) / den
    adx = rma_arr(dx, dp)

    rp = cfg['rsi_period']
    gain = [0.0] + [max(c[i] - c[i - 1], 0.0) for i in range(1, n)]
    loss = [0.0] + [max(c[i - 1] - c[i], 0.0) for i in range(1, n)]
    ag, al = rma_arr(gain, rp), rma_arr(loss, rp)
    rsi = [100.0 if al[i] == 0 else 100.0 - 100.0 / (1.0 + ag[i] / al[i]) for i in range(n)]

    w = cfg['pivot_w']
    ph, pl = [], []
           # (index, harga, known_at)
    for i in range(w, n - w):
        if all(h[i] > h[i - j] and h[i] > h[i + j] for j in range(1, w + 1)):
            ph.append((i, h[i], i + w))
        if all(lo[i] < lo[i - j] and lo[i] < lo[i + j] for j in range(1, w + 1)):
            pl.append((i, lo[i], i + w))

    return {'n': n, 'o': o, 'h': h, 'l': lo, 'c': c, 't': [x['t'] for x in candles],
            'atr': atr, 'adx': adx, 'pdi': pdi, 'mdi': mdi, 'rsi': rsi,
            'ema_f': ema_arr(c, cfg['ema_fast']), 'ema_s': ema_arr(c, cfg['ema_slow']),
            'ph': ph, 'pl': pl,
            'ph_known': [p[2] for p in ph], 'pl_known': [p[2] for p in pl]}


def last_pivots(F, i, kind, k=2):
    """k pivot terakhir yang SUDAH terkonfirmasi pada bar i."""
    piv, known = (F['ph'], F['ph_known']) if kind == 'h' else (F['pl'], F['pl_known'])
    j = bisect_right(known, i)
    return piv[max(0, j - k):j]


def _aligned_strong(F, j, side, adx_min):
    """Tren KUAT searah `side` pada bar j (EMA cepat/lambat, posisi harga, ADX, +DI/-DI)."""
    ef, es, c = F['ema_f'][j], F['ema_s'][j], F['c'][j]
    if side == 'long':
        return ef > es and c > es and F['adx'][j] >= adx_min and F['pdi'][j] > F['mdi'][j]
    return ef < es and c < es and F['adx'][j] >= adx_min and F['mdi'][j] > F['pdi'][j]


def trend_strong_at(F, j, cfg, side):
    return _aligned_strong(F, j, side, cfg['adx_trend_min'])


def bull_strong_at(F, j, cfg):
    return trend_strong_at(F, j, cfg, 'long')


def bear_strong_at(F, j, cfg):
    return trend_strong_at(F, j, cfg, 'short')


def hard_trend_at(F, i, cfg, side):
    """Tren KUAT searah `side` yang terkonfirmasi beberapa bar berturut-turut (bukan sekadar 1 bar)."""
    nb = cfg['bull_confirm_bars']
    if i < nb:
        return False
    if not all(trend_strong_at(F, j, cfg, side) for j in range(i - nb + 1, i + 1)):
        return False
    if side == 'long':
        return F['c'][i] > F['ema_s'][i] + F['atr'][i]
    return F['c'][i] < F['ema_s'][i] - F['atr'][i]


def hard_bull_at(F, i, cfg):
    return hard_trend_at(F, i, cfg, 'long')


def hard_bear_at(F, i, cfg):
    return hard_trend_at(F, i, cfg, 'short')


def shock_at(F, j, cfg):
    if j < 1:
        return False
    ref = F['atr'][j - 1]
    size = max(F['h'][j] - F['l'][j], abs(F['c'][j] - F['c'][j - 1]))
    return size >= cfg['shock_atr'] * ref and size >= cfg['shock_min_pct'] * F['c'][j - 1]


def recent_shock(F, i, cfg):
    nb = cfg['shock_cooldown_bars']
    return any(shock_at(F, j, cfg) for j in range(max(1, i - nb + 1), i + 1))


def warmup_bars(cfg):
    return max(3 * cfg['adx_period'], 2 * cfg['ema_slow'], 100)


def strict_filter_reason(F, i, cfg, side):
    """None bila lolos filter ketat, selain itu alasan penolakan. Kausal (tanpa look-ahead)."""
    adx, rsi, atr = F['adx'][i], F['rsi'][i], F['atr'][i]
    if adx < cfg['strict_adx_min']:
        return f"ketat: ADX {adx:.0f} < {cfg['strict_adx_min']:.0f}"
    lo, hi = cfg[f'strict_rsi_{side}_min'], cfg[f'strict_rsi_{side}_max']
    if not lo <= rsi <= hi:
        return f"ketat: RSI {rsi:.0f} di luar {lo:.0f}-{hi:.0f}"
    sg = 1 if side == 'long' else -1
    if sg * (F['pdi'][i] - F['mdi'][i]) <= 0:
        return 'ketat: +DI/-DI belum searah'
    if sg * (F['ema_f'][i] - F['ema_s'][i]) < cfg['strict_ema_gap_atr'] * atr:
        return 'ketat: EMA cepat/lambat terlalu rapat'
    if cfg['strict_structure']:
        piv = last_pivots(F, i, 'l' if side == 'long' else 'h', 2)
        if len(piv) < 2 or sg * (piv[-1][1] - piv[-2][1]) <= 0:
            return f"ketat: struktur belum {'higher low' if side == 'long' else 'lower high'}"
    return None


def signal_at(F, i, cfg, side=None):
    """Keputusan: layak entry arah `side` ('long'/'short') pada penutupan bar i?
    `side` datang dari REZIM HTF (lihat regime_dir_at). side=None = rezim netral → tidak trade.
    Dipakai identik oleh bot dan backtest."""
    sig = {'ok': False, 'reason': '', 'score': 0.0, 'side': side, 'regime': '-', 'price': 0.0,
           'atr': 0.0, 'atr_pct': 0.0, 'rsi': 0.0, 'adx': 0.0, 'hard_adverse': False,
           'hard_bull': False, 'hard_bear': False, 'shock': False}
    if i < warmup_bars(cfg) or i >= F['n']:
        sig['reason'] = 'data_kurang'
        return sig
    price, atr = F['c'][i], F['atr'][i]
    if price <= 0 or atr <= 0:
        sig['reason'] = 'data_invalid'
        return sig
    atr_pct = atr / price
    ef, es = F['ema_f'][i], F['ema_s'][i]
    adx, rsi = F['adx'][i], F['rsi'][i]
    sig['regime'] = ('bullish_kuat' if side == 'long' else 'bearish_kuat' if side == 'short' else 'netral')
    sig.update(price=price, atr=atr, atr_pct=atr_pct, rsi=rsi, adx=adx,
               hard_bull=hard_bull_at(F, i, cfg), hard_bear=hard_bear_at(F, i, cfg),
               shock=recent_shock(F, i, cfg))
    if side is None:
        sig['reason'] = 'rezim HTF netral — tidak trade'
        return sig
    sig['hard_adverse'] = hard_trend_at(F, i, cfg, opp_side(side))

    lo_i = max(0, i - 100)
    med = statistics.median(F['atr'][lo_i:i]) if i > lo_i else atr
    lb = cfg['pump_lookback']
    if side == 'short':
        move = price - min(F['l'][max(0, i - lb):i + 1])
        move_name = 'baru pump'
        aligned = ef < es and price < es
    else:
        move = max(F['h'][max(0, i - lb):i + 1]) - price
        move_name = 'baru dump'
        aligned = ef > es and price > es

    if atr_pct < cfg['min_atr_pct']:
        sig['reason'] = f'ATR {atr_pct:.2%} terlalu kecil'
    elif atr_pct > cfg['max_atr_pct']:
        sig['reason'] = f'ATR {atr_pct:.2%} terlalu besar'
    elif not aligned:
        sig['reason'] = f"TF entry belum searah rezim ({'EMA turun' if side == 'short' else 'EMA naik'} dulu)"
    elif sig['shock']:
        sig['reason'] = 'gejolak (shock) baru terjadi'
    elif med > 0 and atr > cfg['atr_spike_mult'] * med:
        sig['reason'] = 'ATR melonjak'
    elif move >= cfg['pump_atr'] * atr:
        sig['reason'] = move_name
    elif side == 'short' and rsi < cfg['rsi_min_short']:
        sig['reason'] = f'RSI {rsi:.0f} oversold'
    elif side == 'long' and rsi > cfg['rsi_max_long']:
        sig['reason'] = f'RSI {rsi:.0f} overbought'
    elif side == 'short' and price < ef - cfg['ext_below_ema_atr'] * atr:
        sig['reason'] = 'harga sudah jauh di bawah EMA'
    elif side == 'long' and price > ef + cfg['ext_above_ema_atr'] * atr:
        sig['reason'] = 'harga sudah jauh di atas EMA'
    else:
        score = 40.0
        if adx >= cfg['adx_trend_min']:
            score += 10
        if side == 'short':
            if 45 <= rsi <= 72:
                score += 20
            elif rsi >= cfg['rsi_min_short']:
                score += 8
            if price >= ef:
                score += 15          # jual saat pantulan naik
        else:
            if 28 <= rsi <= 55:
                score += 20
            elif rsi <= cfg['rsi_max_long']:
                score += 8
            if price <= ef:
                score += 15          # beli saat koreksi turun
        sig['score'] = score
        strict = strict_filter_reason(F, i, cfg, side) if cfg.get('entry_filter') == 'strict' else None
        if strict:
            sig['reason'] = strict
        elif score >= cfg['min_score']:
            sig['ok'], sig['reason'] = True, 'ok'
        else:
            sig['reason'] = f'skor {score:.0f} < {cfg["min_score"]:.0f}'
    return sig


# ═══════════════════════════════════════════════════════════════
# REZIM TIMEFRAME TINGGI — penentu arah (long / short / tidak trade)
# ═══════════════════════════════════════════════════════════════
def regime_cfg(cfg):
    """Salinan cfg untuk menghitung fitur HTF dengan EMA 50/200."""
    return {**cfg, 'ema_fast': cfg['regime_ema_fast'], 'ema_slow': cfg['regime_ema_slow']}


def regime_warmup(cfg):
    return cfg['regime_ema_slow'] + 3 * cfg['adx_period']


def regime_dir_at(Fh, j, cfg):
    """Arah rezim pada bar HTF j (bar sudah tutup): 'long' | 'short' | None.
    long  : EMA50>EMA200, close>EMA200, ADX>=min, +DI>-DI, bertahan N bar berturut-turut
    short : cermin. Selain itu None → tidak trade."""
    nb = max(1, cfg['regime_confirm_bars'])
    if j < regime_warmup(cfg) or j >= Fh['n'] or j - nb + 1 < 0:
        return None
    for side in ('long', 'short'):
        if all(_aligned_strong(Fh, k, side, cfg['regime_adx_min']) for k in range(j - nb + 1, j + 1)):
            return side
    return None


def regime_lookup(Fh, cfg, htf_sec=None):
    """UNTUK BACKTEST. Return fungsi f(ltf_close_ms) -> 'long'|'short'|None.
    Hanya memakai bar HTF yang SUDAH TUTUP pada saat itu (tidak ada look-ahead).
    ltf_close_ms = waktu buka bar TF-entry + durasi bar TF-entry."""
    hs = int((htf_sec or granularity_to_seconds(cfg['regime_tf'])) * 1000)
    closes = [t + hs for t in Fh['t']]
    series = [regime_dir_at(Fh, j, cfg) for j in range(Fh['n'])]

    def look(ltf_close_ms):
        j = bisect_right(closes, ltf_close_ms) - 1
        return series[j] if j >= 0 else None
    return look


_REGIME_CACHE = {}


def fetch_regime(client, cfg, symbol, force=False):
    """Rezim HTF live per simbol (di-cache sampai bar HTF berikutnya tutup).
    Return {'dir','label','adx','tf','bar_t'} atau None bila data tidak layak."""
    now_ms = client.now_ms()
    hit = _REGIME_CACHE.get(symbol)
    if hit and not force and now_ms < hit[0]:
        return hit[1]
    gran = cfg['regime_tf']
    if granularity_to_seconds(gran) <= bar_seconds(cfg):
        gran = '1h'
    hs = granularity_to_seconds(gran)
    raw = client.get_candles(symbol, granularity=gran, limit=cfg['regime_candle_limit'])
    candles = closed_only(parse_candles(raw), now_ms, hs)
    if len(candles) < regime_warmup(cfg) + 10:
        return None
    if now_ms - candles[-1]['t'] > 4 * hs * 1000:
        return None
    Fh = compute_features(candles, regime_cfg(cfg))
    j = Fh['n'] - 1
    d = regime_dir_at(Fh, j, cfg)
    reg = {'dir': d, 'label': 'bullish_kuat' if d == 'long' else 'bearish_kuat' if d == 'short' else 'netral',
           'adx': Fh['adx'][j], 'tf': gran, 'bar_t': candles[-1]['t']}
    _REGIME_CACHE[symbol] = (candles[-1]['t'] + 2 * hs * 1000 + 3000, reg)
    return reg


# ═══════════════════════════════════════════════════════════════
# PRESISI HARGA / QTY
# ═══════════════════════════════════════════════════════════════
def _inst_num(inst, keys, default=None):
    for k in keys:
        v = (inst or {}).get(k)
        if v not in (None, ''):
            return v
    return default


def get_precision(inst):
    qp, pp = 3, 2
    try:
        qp = int(_inst_num(inst, ('quantityPrecision', 'sizePrecision', 'qtyPrecision'), qp))
    except (TypeError, ValueError):
        pass
    try:
        pp = int(_inst_num(inst, ('pricePrecision',), pp))
    except (TypeError, ValueError):
        pass
    return qp, pp


def _snap(v, prec, step=None, rounding=ROUND_HALF_UP):
    d = Decimal(repr(float(v)))
    try:
        st = Decimal(str(step)) if step not in (None, '') else None
    except Exception:
        st = None
    if st is not None and st > 0:
        n = (d / st).to_integral_value(rounding=rounding)
        if n * st > 0:
            d = n * st
    return float(d.quantize(Decimal(1).scaleb(-prec), rounding=rounding))


def snap_price(price, inst):
    _, pp = get_precision(inst)
    return _snap(price, pp, _inst_num(inst, ('priceMultiplier', 'priceStep')), ROUND_HALF_UP)


def snap_qty(qty, inst):
    qp, _ = get_precision(inst)
    return _snap(qty, qp, _inst_num(inst, ('quantityMultiplier', 'sizeMultiplier', 'qtyMultiplier')),
                 ROUND_DOWN)


def min_order_amount(inst):
    return _f((inst or {}).get('minOrderAmount')) or 5.0


# ═══════════════════════════════════════════════════════════════
# GRID MARTINGALE LONG/SHORT — perencanaan basket (dipakai bot & backtest)
# ═══════════════════════════════════════════════════════════════
def plan_basket(price, atr, cfg, equity, margin_budget, inst=None, *, side):
    """Rancang basket 2..N order untuk `side` ('long'/'short'). Ukuran dihitung dari batas
    risiko (SL), bukan sebaliknya. Return (plan, 'ok') atau (None, alasan).
    short: level naik di atas harga, SL di atas. long: level turun di bawah harga, SL di bawah."""
    reason = 'tidak_ada_rencana'
    n_max = cfg['grid_orders']
    n_min = 1 if n_max == 1 else 2
    for n in range(n_max, n_min - 1, -1):
        plan, reason = _plan_n(price, atr, cfg, equity, margin_budget, inst, n, side)
        if plan:
            return plan, 'ok'
    return None, reason


def _plan_n(price, atr, cfg, equity, margin_budget, inst, n, side):
    lev = cfg['leverage']
    sg = sgn_of(side)
           # +1 short (adverse = harga naik), -1 long (adverse = harga turun)
    offs = level_offsets(cfg, n, atr, price)
    spacing = offs[1] if n > 1 else 0.0
    p0 = price + sg * first_offset_atr(cfg) * atr
    prices = [p0 + sg * d for d in offs]
    wts = cfg['grid_weights'][:n]
    sl = prices[-1] + sg * cfg['sl_buffer_atr'] * atr
    sum_w = sum(wts)
    sum_wp = sum(w * p for w, p in zip(wts, prices))
    avg_full = sum_wp / sum_w

    liq_pct = max(1.0 / lev - 0.005, 0.002)
           # ≈ jarak likuidasi isolated (MMR ~0.5%) — sama untuk long & short
    if sg * (sl - avg_full) > cfg['sl_liq_ratio'] * liq_pct * avg_full:
        return None, 'SL terlalu dekat likuidasi (turunkan leverage / grid_orders)'

    maker, taker = cfg['maker_bps'] / 1e4, (cfg['taker_bps'] + cfg['slippage_bps']) / 1e4
    e0 = (((taker - maker) + cfg['entry_max_slip_bps'] / 1e4)
          if entry_may_be_taker(cfg) else 0.0)
           # level-1 bisa taker + slippage entry → rugi maksimum dihitung terburuk
    loss_unit = (sum(w * sg * (sl - p) for w, p in zip(wts, prices))
                 + maker * sum_wp + taker * sl * sum_w + e0 * wts[0] * prices[0])
    q_risk = cfg['risk_pct'] * equity / loss_unit if loss_unit > 0 else 0.0
    q_margin = margin_budget * lev / sum_wp if sum_wp > 0 else 0.0
    q0 = min(q_risk, q_margin)
    if q0 <= 0:
        return None, 'modal/risk terlalu kecil'

    qtys = []
    for w in wts:
        q = snap_qty(q0 * w, inst) if inst else q0 * w
        qtys.append(q)
    if inst:
        min_amt, min_q = min_order_amount(inst), _f(inst.get('minOrderQty'))
        for q, p in zip(qtys, prices):
            if q <= 0 or (min_q and q < min_q) or q * p < min_amt * 1.02:
                return None, f'di bawah min order (modal terlalu kecil untuk {n} order)'
    pr = [snap_price(p, inst) if inst else p for p in prices]
    sl_r = snap_price(sl, inst) if inst else sl
    notional = sum(q * p for q, p in zip(qtys, pr))
    max_loss = (sum(q * sg * (sl_r - p) for q, p in zip(qtys, pr))
                + maker * notional + taker * sl_r * sum(qtys) + e0 * qtys[0] * pr[0])
    return {'n': n, 'side': side, 'spacing': spacing, 'atr': atr, 'sl': sl_r,
            'levels': [{'idx': k, 'price': p, 'qty': q} for k, (p, q) in enumerate(zip(pr, qtys))],
            'margin_full': notional / lev, 'notional_full': notional,
            'max_loss': max_loss, 'avg_full': sum(q * p for q, p in zip(qtys, pr)) / sum(qtys)}, 'ok'


def tp_price_for(avg, atr, cfg, breakeven=False, taker_frac=0.0, *, side):
    """TP gabungan. short: DI BAWAH harga rata-rata. long: DI ATAS harga rata-rata.
    Selalu ≥ biaya + laba bersih minimum. taker_frac: porsi posisi yang masuk via market
    (fee lebih mahal) → TP ikut digeser."""
    fee = fee_roundtrip_pct(cfg, taker_frac)
    if breakeven:
        dist = fee + cfg['be_extra_pct']
    else:
        dist = max(cfg['tp_atr_mult'] * atr / avg, cfg['tp_min_net_pct'] + fee)
    return avg * (1.0 - sgn_of(side) * dist)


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
                print(f"  ⚠ state rusak ({e}), pakai .bak")
                try:
                    return json.loads(bak.read_text(encoding='utf-8'))
                except Exception:
                    pass
            print("  ⚠ state rusak — mulai baru")
    return {}


def save_state(state):
    content = json.dumps({k: v for k, v in state.items() if not str(k).startswith('_')},
                         indent=2, default=str)
    try:
        if STATE_FILE.exists():
            shutil.copy2(STATE_FILE, STATE_FILE.with_suffix('.json.bak'))
        tmp = STATE_FILE.with_suffix('.json.tmp')
        tmp.write_text(content, encoding='utf-8')
        tmp.replace(STATE_FILE)
    except Exception as e:
        print(f"  ⚠ save state gagal: {e}")


def sym_state_of(state, symbol):
    return state.setdefault('sym_state', {}).setdefault(symbol, {})


def basket_symbols(state):
    return [s for s, ss in (state.get('sym_state') or {}).items() if ss.get('basket')]


# ═══════════════════════════════════════════════════════════════
# SINYAL PER SIMBOL (cache per bar — candle diambil hanya saat ada bar baru)
# ═══════════════════════════════════════════════════════════════
def fetch_signal(client, cfg, symbol, ss=None, force=False, side=None):
    """Sinyal dari candle TUTUP terakhir; None bila data tidak layak.
    side=None  : arah ditentukan REZIM HTF (untuk kandidat entry baru).
    side=<arah>: untuk basket yang sudah berjalan — arah dipaksa, rezim tetap dilaporkan
                 di sig['regime_dir'] supaya sync_basket bisa membatalkan level yang belum terisi."""
    bar_ms = bar_seconds(cfg) * 1000
    now_ms = client.now_ms()
    c = ss.get('sig') if ss is not None else None
    if (c and not force and now_ms < ss.get('next_fetch_ms', 0)
            and (side is None or c.get('side') == side)):
        return c
    raw = client.get_candles(symbol, limit=cfg['candle_limit'])
    candles = closed_only(parse_candles(raw), now_ms, bar_seconds(cfg))
    if len(candles) < warmup_bars(cfg) + 5:
        return None
    if now_ms - candles[-1]['t'] > 4 * bar_ms:
        print(f"    ⚠ {symbol}: candle basi (feed terlambat) — dilewati")
        return None
    F = compute_features(candles, cfg)
    reg = None
    try:
        reg = fetch_regime(client, cfg, symbol, force=force)
    except Exception as e:
        print(f"    ⚠ {symbol}: rezim HTF gagal dibaca ({e})")
    reg_dir = reg['dir'] if reg else None
    sig = signal_at(F, F['n'] - 1, cfg, side or reg_dir)
    sig['regime_dir'] = reg_dir
    sig['regime_adx'] = reg['adx'] if reg else 0.0
    sig['regime'] = reg['label'] if reg else 'rezim_n/a'
    if side is None and reg is None:
        sig['ok'], sig['reason'] = False, 'rezim HTF tidak tersedia'
    sig['bar_t'] = candles[-1]['t']
    if ss is not None:
        ss['sig'] = sig
        ss['next_fetch_ms'] = candles[-1]['t'] + 2 * bar_ms + 3000
    return sig


# ═══════════════════════════════════════════════════════════════
# SCREENER
# ═══════════════════════════════════════════════════════════════
STABLECOIN = {'USDC', 'USDE', 'FDUSD', 'TUSD', 'DAI', 'USDD', 'USDT'}


def is_rwa_inst(inst):
    return str(inst.get('isRwa', '')).strip().upper() in ('YES', 'TRUE', '1')


def screen_universe(client, cfg, equity, verbose=True):
    """Return (picked, rows). picked = simbol yang LAYAK entry sekarang (arah per rezim HTF), urut skor."""
    insts = client.get_instruments()
    inst_map = {i['symbol']: i for i in insts if i.get('symbol')}
    client._inst_cache, client._inst_ts = inst_map, time.time()
    tickers = {t['symbol']: t for t in client.get_tickers_all() if t.get('symbol')}
    budget = equity * cfg['usable_pct'] / cfg['max_symbols']

    cands, rej = [], {'stablecoin': 0, 'blacklist': 0, 'rwa': 0, 'vol': 0, 'spread': 0, 'data': 0}
    for sym, inst in inst_map.items():
        if not sym.endswith('USDT'):
            continue
        base = sym[:-4].upper()
        if base in STABLECOIN:
            rej['stablecoin'] += 1
            continue
        if cfg['watchlist'] and base not in cfg['watchlist']:
            continue
        if base in cfg['blacklist']:
            rej['blacklist'] += 1
            continue
        if cfg['exclude_rwa'] and is_rwa_inst(inst) and base not in cfg['watchlist']:
            rej['rwa'] += 1
            continue
        t = tickers.get(sym)
        if not t:
            rej['data'] += 1
            continue
        vol24, bid, ask, last = (_f(t.get('turnover24h')), _f(t.get('bid1Price')),
                                 _f(t.get('ask1Price')), _f(t.get('lastPrice')))
        if min(bid, ask, last) <= 0:
            rej['data'] += 1
            continue
        if vol24 < cfg['min_vol24_usdt']:
            rej['vol'] += 1
            continue
        spread = (ask - bid) / last * 10_000
        if spread > cfg['max_spread_bps']:
            rej['spread'] += 1
            continue
        cands.append({'symbol': sym, 'vol24': vol24, 'spread': spread, 'last': last})
    cands.sort(key=lambda x: x['vol24'], reverse=True)
    cands = cands[:cfg['top_volume']]

    rows, picked = [], []
    for c in cands:
        row = {**c, 'ok': False, 'reason': '', 'score': 0.0}
        try:
            sig = fetch_signal(client, cfg, c['symbol'], None, force=True)
        except Exception as e:
            sig = None
            row['reason'] = f'error candle: {str(e)[:40]}'
        if sig is None:
            row['reason'] = row['reason'] or 'data candle kurang/basi'
        else:
            row.update(sig_ok=sig['ok'], side=sig.get('side'), regime=sig['regime'], score=sig['score'],
                       atr_pct=sig['atr_pct'], adx=sig['adx'], rsi=sig['rsi'], reason=sig['reason'])
            if sig['ok']:
                plan, why = plan_basket(sig['price'], sig['atr'], cfg, equity, budget,
                                        inst_map.get(c['symbol']), side=sig['side'])
                if plan:
                    row['ok'] = True
                    row['max_loss'] = plan['max_loss']
                    picked.append((sig['score'] + min(math.log10(max(c['vol24'], 1e6) / 1e6) * 5, 15),
                                   c['symbol']))
                else:
                    row['reason'] = why
        rows.append(row)
    picked.sort(reverse=True)
    picked = [s for _, s in picked]

    if verbose:
        print(f"\n[SCAN] TF={cfg['granularity']} | kandidat likuid={len(cands)} | "
              f"ditolak awal: {rej}")
        print(f"  {'Symbol':14s} {'Vol(M)':>7s} {'Spr':>4s} {'ATR%':>6s} {'ADX':>5s} {'RSI':>4s} "
              f"{'Rezim':13s} {'Skor':>5s} Hasil")
        for r in rows:
            print(f"  {r['symbol']:14s} {r['vol24']/1e6:>7.1f} {r['spread']:>4.1f} "
                  f"{r.get('atr_pct', 0)*100:>5.2f}% {r.get('adx', 0):>5.1f} {r.get('rsi', 0):>4.0f} "
                  f"{r.get('regime', '-'):13s} {r['score']:>5.0f} "
                  f"{('✅ LAYAK ' + str(r.get('side') or '').upper()) if r['ok'] else '✖ ' + r['reason']}")
        sides = {r['symbol']: r.get('side') for r in rows}
        print(f"  LAYAK: {[f'{s}({sides.get(s)})' for s in picked]}")
    return picked, rows


# ═══════════════════════════════════════════════════════════════
# EKSEKUSI ORDER
# ═══════════════════════════════════════════════════════════════
def _resolve_order_id(client, symbol, client_oid):
    time.sleep(0.4)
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


def exec_order(client, symbol, side, pos_side, qty, price, inst, reduce_only=False, tag='', tif=None):
    """Pasang limit order. Return {'order_id','client_oid','qty','price'} atau None."""
    qty_r = snap_qty(qty, inst)
    price_r = snap_price(price, inst)
    if qty_r <= 0:
        print(f"    ⚠ skip {symbol}: qty {qty:.8g} → 0")
        return None
    if not reduce_only:
        min_q = _f((inst or {}).get('minOrderQty'))
        if (min_q and qty_r < min_q) or qty_r * price_r < min_order_amount(inst):
            print(f"    ⚠ skip {symbol}: di bawah min order ({qty_r}×{price_r})")
            return None
    coid = new_client_oid(tag)
    print(f"    → LIMIT {side.upper()} {symbol} {fmt_num(qty_r)} @ {fmt_num(price_r)}"
          f"{' (close)' if reduce_only else ''}{' [post-only]' if tif == 'post_only' else ''}")
    try:
        res = client.place_order(symbol, side, pos_side, 'limit', qty_r, price=price_r,
                                 reduce_only=reduce_only, client_oid=coid, tif=tif)
    except Exception as e:
        print(f"    ❌ ORDER DITOLAK: {e}")
        log_journal({'event': 'order_reject', 'symbol': symbol, 'side': side,
                     'qty': qty_r, 'price': price_r, 'error': str(e)})
        telegram_alert(f"Order ditolak {symbol} {side}: {e}", 'WARN')
        return None
    oid = (res or {}).get('orderId') if isinstance(res, dict) else None
    if not oid:
        oid = _resolve_order_id(client, symbol, coid)
    return {'order_id': oid, 'client_oid': coid, 'qty': qty_r, 'price': price_r}


def exec_market(client, symbol, side, pos_side, qty, inst, tag=''):
    """Kirim market order pembuka posisi. Return {'order_id','client_oid','qty'} atau None."""
    qty_r = snap_qty(qty, inst)
    if qty_r <= 0:
        print(f"    ⚠ skip {symbol}: qty {qty:.8g} → 0")
        return None
    coid = new_client_oid(tag)
    print(f"    → MARKET {side.upper()} {symbol} {fmt_num(qty_r)}")
    try:
        res = client.place_order(symbol, side, pos_side, 'market', qty_r, client_oid=coid)
    except Exception as e:
        print(f"    ❌ MARKET DITOLAK: {e}")
        log_journal({'event': 'order_reject', 'symbol': symbol, 'side': side,
                     'qty': qty_r, 'type': 'market', 'error': str(e)})
        telegram_alert(f"Market ditolak {symbol} {side}: {e}", 'WARN')
        return None
    oid = (res or {}).get('orderId') if isinstance(res, dict) else None
    if not oid:
        oid = _resolve_order_id(client, symbol, coid)
    return {'order_id': oid, 'client_oid': coid, 'qty': qty_r}


def price_tick(inst):
    _, pp = get_precision(inst)
    try:
        st = float(_inst_num(inst, ('priceMultiplier', 'priceStep'), 0) or 0)
    except (TypeError, ValueError):
        st = 0.0
    return st if st > 0 else 10.0 ** (-pp)


def find_pos(positions, symbol, hedge, side):
    """Posisi `side` ('long'/'short') pada simbol ini, atau None."""
    for p in positions:
        if p.get('symbol') != symbol or pos_qty_of(p) <= 0:
            continue
        ps = pos_side_of(p)
        if hedge and ps != side:
            continue
        if not hedge and ps in ('long', 'short') and ps != side:
            continue
        return {'qty': pos_qty_of(p), 'avg': _f(p.get('avgPrice')), 'mark': _f(p.get('markPrice')),
                'liq': _f(p.get('liquidationPrice')), 'upnl': _f(p.get('unrealisedPnl')), 'side': side}
    return None


def find_any_pos(positions, symbol, hedge):
    """(side, pos) pertama yang ditemukan pada simbol ini, atau None. Untuk adopsi posisi tanpa basket."""
    for side in ('long', 'short'):
        pos = find_pos(positions, symbol, hedge, side)
        if pos:
            return side, pos
    return None


def find_short(positions, symbol, hedge):
    return find_pos(positions, symbol, hedge, 'short')


def near_liquidation(pos, mark, cfg):
    """Dekat likuidasi? Rasio-berbasis: guard lama (4% absolut) menutup posisi sehat di simbol
    yang likuidasinya memang dekat (saham perp/BCH). Sekarang: sisa jarak < lantai absolut,
    ATAU harga sudah menempuh sebagian besar jarak entry→likuidasi."""
    if pos['liq'] <= 0 or mark <= 0:
        return False
    remain = abs(pos['liq'] - mark)
    total = abs(pos['liq'] - (pos['avg'] or mark))
    return remain / mark < cfg['near_liq_dist'] or (total > 0 and remain / total < cfg['near_liq_ratio'])


def liq_report(pos, b, cfg):
    """Bandingkan jarak likuidasi NYATA (dari exchange) dengan asumsi rencana (≈ 1/lev − 0,5%)."""
    if pos['liq'] <= 0 or pos['avg'] <= 0:
        return None
    real = abs(pos['liq'] - pos['avg']) / pos['avg']
    planned = max(1.0 / cfg['leverage'] - 0.005, 0.002)
    sl_dist = abs(b['sl'] - pos['avg']) / pos['avg']
    return {'real': real, 'planned': planned, 'sl_dist': sl_dist,
            'tight': real < 0.6 * planned, 'sl_unsafe': sl_dist > cfg['sl_liq_ratio'] * real}


def live_risk_problem(cfg):
    """Daftar alasan menolak LIVE karena pengaturan terlalu berisiko (override: ALLOW_HIGH_RISK=yes)."""
    if cfg.get('allow_high_risk'):
        return []
    out = []
    if cfg['margin_mode'] != 'isolated':
        out.append("MARGIN_MODE harus isolated (cross mempertaruhkan seluruh akun)")
    if cfg['risk_pct'] > 0.05:
        out.append(f"RISK_PCT {cfg['risk_pct']:.1%} > 5% per basket")
    if cfg['risk_pct'] * cfg['max_symbols'] > 0.10:
        out.append(f"RISK_PCT × MAX_SYMBOLS = {cfg['risk_pct'] * cfg['max_symbols']:.1%} > 10% equity")
    if cfg['leverage'] > 20:
        out.append(f"LEVERAGE {cfg['leverage']}x > 20x")
    if cfg['max_dd'] > 0.30:
        out.append(f"MAX_DD {cfg['max_dd']:.0%} > 30%")
    return out


def print_live_banner(client, cfg):
    try:
        eq = client.get_balance().get('USDT') or 0.0
    except Exception as e:
        print(f"  ⚠ equity tidak terbaca untuk banner: {e}")
        return
    print("\n" + "═" * 66)
    print(f"  LIVE | equity ${eq:.2f} | lev {cfg['leverage']}x {cfg['margin_mode']} | slot {cfg['max_symbols']}")
    print(f"  Rugi maks per basket (SL kena) : ≈ ${eq * cfg['risk_pct']:.2f} ({cfg['risk_pct']:.1%})")
    print(f"  Rugi maks semua slot bersamaan : ≈ ${eq * cfg['risk_pct'] * cfg['max_symbols']:.2f}")
    print(f"  Entry baru berhenti bila rugi harian {cfg['daily_loss_limit']:.0%} "
          f"(${eq * cfg['daily_loss_limit']:.2f}); kill-switch DD {cfg['max_dd']:.0%} "
          f"(equity ≤ ${eq * (1 - cfg['max_dd']):.2f})")
    print("═" * 66)


def acquire_lock(kind):
    """Cegah dua proses bot berjalan bersamaan (order ganda). Lock = file PID."""
    path = Path(f'bot_{kind}.lock')
    me = os.getpid()
    if path.exists():
        try:
            pid = int(path.read_text().strip() or 0)
        except (ValueError, OSError):
            pid = 0
        alive = False
        if pid and pid != me and os.name != 'nt':
            try:
                os.kill(pid, 0)
                alive = True
            except PermissionError:
                alive = True
            except OSError:
                alive = False
        if alive:
            print(f"⛔ Bot ({kind}) sudah berjalan (PID {pid}). Hentikan dulu, atau hapus {path} bila yakin tidak ada.")
            sys.exit(1)
    path.write_text(str(me))

    def _release():
        try:
            if path.exists() and path.read_text().strip() == str(me):
                path.unlink()
        except OSError:
            pass
    atexit.register(_release)
    return path


def hard_close(client, symbol, b=None, reason='close'):
    """Batalkan order milik bot + SL strategy, lalu tutup posisi dengan market.
    Arah dari basket; tanpa basket (mis. --close-all) kedua arah dicoba."""
    for lv in (b or {}).get('levels', []):
        if lv.get('state') == 'pending':
            lv['state'] = 'cancelled'            # agar tidak terhitung "terisi" di laporan
    try:
        client.cancel_ours(symbol)
    except Exception as e:
        print(f"    ⚠ cancel order {symbol}: {e}")
    if b and b.get('sl_order_id'):
        try:
            client.cancel_strategy_order(b['sl_order_id'])
        except Exception:
            pass
    for side in ([bside(b)] if b else ['long', 'short']):
        try:
            if client.close_position(symbol, side):
                print(f"    🔴 posisi {side.upper()} {symbol} ditutup ({reason})")
        except Exception as e:
            print(f"    🚨 GAGAL menutup {side} {symbol}: {e}")
            telegram_alert(f"GAGAL menutup {side} {symbol} ({reason}): {e} — periksa manual!", 'CRIT')
    if b is not None:
        b['closing_reason'] = reason


# ═══════════════════════════════════════════════════════════════
# BASKET: buka
# ═══════════════════════════════════════════════════════════════
def funding_block(client, cfg, symbol, side):
    """Alasan menolak entry karena funding mahal untuk arah ini, atau None.
    Funding positif dibayar LONG, negatif dibayar SHORT."""
    if not cfg['funding_max']:
        return None
    try:
        rate = client.get_funding(symbol)
    except Exception as e:
        print(f"    ⚠ funding {symbol} tidak terbaca ({e}) — filter dilewati")
        return None
    if rate is None:
        return None
    cost = rate if side == 'long' else -rate
    return f"funding {rate:+.4%}/8j mahal untuk {side}" if cost > cfg['funding_max'] else None


def size_multiplier(cfg, regime_adx):
    if not cfg['regime_sizing'] or not regime_adx:
        return 1.0
    lo, hi = cfg['regime_adx_min'], max(cfg['size_adx_strong'], cfg['regime_adx_min'] + 1)
    x = max(0.0, min(1.0, (regime_adx - lo) / (hi - lo)))
    return cfg['size_min_mult'] + x * (cfg['size_max_mult'] - cfg['size_min_mult'])


def sized_plan(price, atr, cfg, equity, inst, side, mult):
    """plan_basket dengan risiko DAN margin diskalakan. Risiko maks tetap 5% (atau RISK_PCT bila
    sudah lebih tinggi); total margin semua slot tidak melebihi 90% equity (atau USABLE_PCT)."""
    risk = min(cfg['risk_pct'] * mult, max(cfg['risk_pct'], 0.05))
    usable = min(cfg['usable_pct'] * mult, max(cfg['usable_pct'], 0.90))
    budget = equity * usable / cfg['max_symbols']
    return plan_basket(price, atr, {**cfg, 'risk_pct': risk}, equity, budget, inst, side=side)


def record_perf(state, cfg, symbol, net, now=None):
    now = now or time.time()
    p = state.setdefault('perf', {}).setdefault(symbol, {'nets': [], 'ban_until': 0})
    p['nets'] = (p['nets'] + [round(net, 6)])[-cfg['perf_window']:]
    if not cfg['symbol_perf'] or len(p['nets']) < cfg['perf_min_trades']:
        return
    if profit_factor(p['nets']) < cfg['perf_ban_pf']:
        p['ban_until'] = now + cfg['perf_ban_hours'] * 3600
        print(f"    ⛔ {symbol}: PF {profit_factor(p['nets']):.2f} dari {len(p['nets'])} basket — "
              f"diblokir {cfg['perf_ban_hours']:.0f} jam")
        log_journal({'event': 'symbol_banned', 'symbol': symbol, 'pf': round(profit_factor(p['nets']), 3)})
        p['nets'] = []            # setelah masa blokir, dinilai dari awal


def profit_factor(nets):
    gain = sum(x for x in nets if x > 0)
    loss = -sum(x for x in nets if x <= 0)
    return gain / loss if loss > 0 else float('inf')


def rank_by_perf(state, cfg, symbols, now=None):
    """Buang simbol yang diblokir; yang PF-nya rendah dipindah ke urutan belakang."""
    if not cfg['symbol_perf']:
        return symbols
    now, perf = now or time.time(), state.get('perf', {})

    def weak(s):
        nets = perf.get(s, {}).get('nets', [])
        return len(nets) >= cfg['perf_min_trades'] and profit_factor(nets) < cfg['perf_low_pf']
    return sorted((s for s in symbols if now >= perf.get(s, {}).get('ban_until', 0)), key=weak)


def open_basket(client, state, cfg, symbol, sig, inst, equity, avail, dry_run):
    side = sig.get('side')
    if side not in ('long', 'short'):
        print(f"    ⏭  {symbol}: tidak ada arah dari rezim HTF — tidak trade")
        return None
    blocked = funding_block(client, cfg, symbol, side)
    if blocked:
        print(f"    ⏭  {symbol}: {blocked}")
        return None
    sg, osd = sgn_of(side), open_side_of(side)
    mode = cfg['entry_mode']
    base_px, tk = sig['price'], None
    if mode != 'limit_far':
        try:
            tk = client.get_ticker(symbol)
        except Exception as e:
            print(f"    ⚠ ticker {symbol} gagal: {e}")
        if not tk:
            print(f"    ⏭  {symbol}: ticker tidak tersedia — mode {mode} butuh bid/ask")
            return None
        spread = (tk['ask'] - tk['bid']) / tk['last'] * 10_000
        if spread > cfg['max_spread_bps']:
            print(f"    ⏭  {symbol}: spread {spread:.1f} bps > {cfg['max_spread_bps']:.1f} — entry ditunda")
            return None
        # short menjual: market di bid, limit tipis DI ATAS ask. long membeli: market di ask, limit tipis DI BAWAH bid.
        if side == 'short':
            base_px = tk['bid'] if mode == 'market' else tk['ask']
        else:
            base_px = tk['ask'] if mode == 'market' else tk['bid']
        if abs(base_px - sig['price']) > cfg['entry_stale_atr'] * sig['atr']:
            print(f"    ⏭  {symbol}: harga live {base_px:.6g} menyimpang dari harga sinyal "
                  f"{sig['price']:.6g} > {cfg['entry_stale_atr']} ATR — sinyal dianggap basi")
            return None
    mult = size_multiplier(cfg, sig.get('regime_adx'))
    plan, why = sized_plan(base_px, sig['atr'], cfg, equity, inst, side, mult)
    if plan and mult != 1.0:
        print(f"    ⚖ ADX rezim {sig['regime_adx']:.0f} → ukuran ×{mult:.2f}")
    if not plan:
        print(f"    ⏭  {symbol}: tidak ada rencana basket — {why}")
        return None
    if tk and mode in ('limit_near', 'hybrid'):
        # limit tipis harus benar-benar resting (maker): short > ask, long < bid. Geser 1 tick bila perlu.
        ref = tk['ask'] if side == 'short' else tk['bid']
        l1 = plan['levels'][0]['price']
        if sg * (l1 - ref) <= 0:
            d = (ref + sg * price_tick(inst)) - l1
            for lv in plan['levels']:
                lv['price'] = snap_price(lv['price'] + d, inst)
            plan['sl'] = snap_price(plan['sl'] + d, inst)
    print(f"    📐 {symbol} {side.upper()} {plan['n']} order | entry {mode} | spacing {plan['spacing']:.6g} | "
          f"SL {plan['sl']:.6g} | rugi maks ${plan['max_loss']:.2f} "
          f"({plan['max_loss'] / equity:.1%} equity) | margin penuh ${plan['margin_full']:.2f}")
    if avail is not None and plan['margin_full'] > avail * 0.98:
        print(f"    ⏭  {symbol}: saldo tersedia ${avail:.2f} < margin ${plan['margin_full']:.2f}")
        return None
    if dry_run:
        for lv in plan['levels']:
            kind = ('MARKET' if (lv['idx'] == 0 and mode == 'market') else
                    'LIMIT post-only' if (lv['idx'] == 0 and mode in ('limit_near', 'hybrid')
                                          and cfg['entry_post_only']) else 'LIMIT')
            print(f"    [DRY] {osd.upper()} {symbol} L{lv['idx'] + 1} qty={lv['qty']} @ {lv['price']} ({kind})")
        if mode == 'hybrid':
            lim = (f"bid ≥ L1 − {cfg['entry_max_slip_bps']:.0f} bps" if side == 'short'
                   else f"ask ≤ L1 + {cfg['entry_max_slip_bps']:.0f} bps")
            print(f"    [DRY] hybrid: bila L1 belum terisi {cfg['entry_chase_sec']} dtk → market (syarat {lim})")
        return None
    try:
        client.set_leverage(symbol, cfg['leverage'])
    except Exception as e:
        print(f"    ❌ set_leverage gagal: {e} — simbol dilewati")
        log_journal({'event': 'leverage_fail', 'symbol': symbol, 'error': str(e)})
        return None

    levels, taker_qty = [], 0.0
    for lv in plan['levels']:
        market_fill = False
        if lv['idx'] == 0 and mode == 'market':
            r = exec_market(client, symbol, osd, side, lv['qty'], inst, tag='e0')
            market_fill = bool(r)
        elif lv['idx'] == 0 and mode in ('limit_near', 'hybrid') and cfg['entry_post_only']:
            r = exec_order(client, symbol, osd, side, lv['qty'], lv['price'], inst,
                           tag='e0', tif='post_only')
            if not r:
                # post-only ditolak (harga sudah menembus) → coba sekali di sisi book terbaru
                try:
                    tk2 = client.get_ticker(symbol)
                except Exception:
                    tk2 = None
                if tk2:
                    if side == 'short':
                        px2 = snap_price(max(lv['price'], tk2['ask'] + price_tick(inst)), inst)
                    else:
                        px2 = snap_price(min(lv['price'], tk2['bid'] - price_tick(inst)), inst)
                    nxt = plan['levels'][1]['price'] if len(plan['levels']) > 1 else sg * float('inf')
                    if sg * px2 < sg * nxt:
                        r = exec_order(client, symbol, osd, side, lv['qty'], px2, inst,
                                       tag='e0', tif='post_only')
                        if r:
                            lv['price'] = px2
        else:
            r = exec_order(client, symbol, osd, side, lv['qty'], lv['price'], inst, tag=f"e{lv['idx']}")
        ok = bool(r and r['order_id'])
        if market_fill:
            taker_qty = r['qty']
        levels.append({'idx': lv['idx'], 'price': lv['price'], 'qty': lv['qty'],
                       'order_id': r['order_id'] if r else None,
                       'client_oid': r['client_oid'] if r else None,
                       'state': ('gone' if market_fill else 'pending') if (ok or market_fill) else 'cancelled',
                       **({'market': True} if market_fill else {})})
        if lv['idx'] == 0 and not (ok or market_fill):
                   # level-1 wajib; kalau gagal batalkan semua
            ids = [x['client_oid'] for x in levels if x['client_oid']]
            if ids:
                client.cancel_ours(symbol, only_ids=set(ids))
            print("    ❌ level-1 gagal — basket dibatalkan")
            return None
    b = {'symbol': symbol, 'side': side, 'created_ts': time.time(), 'created_ms': client.now_ms() - 2000,
         'atr': plan['atr'], 'sl': plan['sl'], 'n': plan['n'], 'max_loss': plan['max_loss'],
         'levels': levels, 'phase': 'pending', 'opened_ts': None, 'avg': 0.0, 'pos_qty': 0.0,
         'tp_order_id': None, 'tp_coid': None, 'tp_price': None, 'tp_qty': 0.0, 'be': False,
         'sl_order_id': None, 'sl_coid': None, 'sl_fail': 0, 'sl_soft': False,
         'sl_replaced': 0, 'sl_checked_ts': 0, 'first_price': plan['levels'][0]['price'],
         'entry_mode': mode, 'entry_taker': taker_qty > 0, 'taker_qty': taker_qty,
         'chase_after_ts': time.time() + cfg['entry_chase_sec'],
         'chase_done': mode != 'hybrid'}
    log_journal({'event': 'basket_open', 'symbol': symbol, 'side': side, 'n': plan['n'], 'sl': plan['sl'],
                 'entry_mode': mode, 'max_loss': plan['max_loss'], 'regime': sig.get('regime'),
                 'size_mult': round(mult, 3), 'regime_adx': round(sig.get('regime_adx') or 0, 1),
                 'levels': [(x['price'], x['qty']) for x in levels]})
    telegram_alert(f"Basket {symbol} {side.upper()} {plan['n']} order ({mode}), SL {plan['sl']:.6g}, "
                   f"rugi maks ${plan['max_loss']:.2f}", 'INFO')
    return b


# ═══════════════════════════════════════════════════════════════
# BASKET: kelola (TP gabungan, SL basket, pembatalan level)
# ═══════════════════════════════════════════════════════════════
def _basket_known_ids(b):
    ids = set()
    for lv in b['levels']:
        ids.update(x for x in (lv.get('order_id'), lv.get('client_oid')) if x)
    ids.update(x for x in (b.get('tp_order_id'), b.get('tp_coid')) if x)
    return ids


def filled_qty(client, symbol, lv):
    """Qty order level yang benar-benar terisi menurut exchange; None bila tidak diketahui."""
    try:
        for o in client.get_history_orders(symbol, limit=100):
            if ((lv.get('order_id') and o.get('orderId') == lv['order_id'])
                    or (lv.get('client_oid') and o.get('clientOid') == lv['client_oid'])):
                return _f(o.get('cumExecQty'))
    except Exception as e:
        print(f"    ⚠ riwayat order {symbol} gagal ({e})")
    return None


def cancel_pending_levels(client, symbol, b, why):
    pending = [lv for lv in b['levels'] if lv['state'] == 'pending']
    ids = [lv['order_id'] for lv in pending if lv.get('order_id')]
    n = 0
    for oid in ids:
        try:
            client.cancel_order(symbol, oid)
            n += 1
        except RuntimeError:
            pass
    for lv in pending:
        done = filled_qty(client, symbol, lv) or 0.0
        lv['filled_qty'] = done
        lv['state'] = 'gone' if done >= lv['qty'] * 0.999 else 'partial' if done > 0 else 'cancelled'
        if lv['state'] == 'partial':
            print(f"    ◐ {symbol}: level {lv['idx'] + 1} terisi sebagian {done:.6g}/{lv['qty']:.6g}")
            log_journal({'event': 'partial_fill', 'symbol': symbol, 'level': lv['idx'] + 1,
                         'filled': done, 'qty': lv['qty']})
    if ids:
        print(f"    ⚪ {symbol}: {n}/{len(ids)} order belum terisi dibatalkan ({why})")
        log_journal({'event': 'levels_cancelled', 'symbol': symbol, 'why': why, 'n': n})
    return n


def has_fill(client, symbol, b):
    """Setelah level dibatalkan: adakah yang sempat terisi? Ya → basket TIDAK boleh dibuang."""
    if any(lv['state'] in ('gone', 'partial') for lv in b['levels']):
        return True
    return _still_has_position(client, symbol, client.is_hedge(), bside(b))


def ensure_sl(client, cfg, symbol, b, now):
    if b['sl_soft']:
        return
    need = False
    if not b['sl_order_id']:
        need = True
    elif now - b['sl_checked_ts'] > 120:
        b['sl_checked_ts'] = now
        try:
            live = {x for o in client.get_unfilled_strategy_orders()
                    if o.get('symbol') == symbol for x in (o.get('orderId'), o.get('clientOid')) if x}
            if b['sl_order_id'] not in live and b.get('sl_coid') not in live:
                if b['sl_replaced'] < 3:
                    print(f"    ⚠ SL exchange {symbol} tidak ditemukan — pasang ulang")
                    need = True
        except Exception:
            pass
    if not need:
        return
    was_replacement = bool(b['sl_order_id'])
    coid = new_client_oid('s')
    try:
        res = client.place_position_sl(symbol, bside(b), b['sl'], coid)
        b['sl_order_id'] = (res or {}).get('orderId') or coid
        b['sl_coid'], b['sl_fail'], b['sl_checked_ts'] = coid, 0, now
        if was_replacement:
            b['sl_replaced'] += 1
        print(f"    🛡 SL basket {symbol} dipasang @ {b['sl']:.6g}")
    except Exception as e:
        b['sl_fail'] += 1
        print(f"    ⚠ SL exchange gagal ({b['sl_fail']}/3): {e}")
        if b['sl_fail'] >= 3:
            b['sl_soft'] = True
            telegram_alert(f"SL exchange {symbol} gagal 3x ({e}). Bot memakai SL software "
                           f"(dicek tiap {CFG['poll_interval_sec']}s) — awasi manual!", 'CRIT')


def ensure_tp(client, cfg, symbol, b, pos, open_ids, open_coids, inst, now):
    bars_open = (now - (b['opened_ts'] or now)) / bar_seconds(cfg)
    be = bars_open >= cfg['be_after_bars'] or bool(b.get('soft_since'))
    side = bside(b)
    tp_px = snap_price(tp_price_for(b['avg'], b['atr'], cfg, breakeven=be,
                                    taker_frac=_taker_frac(b, pos['qty']), side=side), inst)
    tp_open = (b['tp_order_id'] in open_ids) or (b['tp_coid'] in open_coids)
    qty_diff = abs(b['tp_qty'] - pos['qty']) > max(pos['qty'] * 0.003, 1e-12)
    if tp_open and not qty_diff and be == b['be']:
        return
    if tp_open:
        try:
            client.cancel_ours(symbol, only_ids={x for x in (b['tp_order_id'], b['tp_coid']) if x})
        except Exception as e:
            print(f"    ⚠ cancel TP lama: {e}")
    r = exec_order(client, symbol, close_side_of(side), side, pos['qty'], tp_px, inst,
                   reduce_only=True, tag='t')
    if r:
        b.update(tp_order_id=r['order_id'], tp_coid=r['client_oid'], tp_price=tp_px,
                 tp_qty=pos['qty'], be=be)
        print(f"    🎯 TP {symbol} {'(break-even) ' if be else ''}@ {tp_px:.6g} qty={pos['qty']:.6g}")
    else:
        b.update(tp_order_id=None, tp_coid=None, tp_qty=0.0)


MANUAL_REASONS = ('close_all', 'shutdown', 'kill_switch_dd', 'batas_harian')


def settle_closed_basket(client, state, cfg, sym, ss):
    """Setelah penutupan paksa/manual: catat hasil basket (journal + statistik) sebelum dibuang.
    Tanpa ini PnL basket yang ditutup lewat --close-all / kill-switch hilang dari catatan."""
    b = ss.get('basket')
    if not b:
        return
    if b.get('phase') == 'open' or any(lv.get('state') in ('gone', 'partial') for lv in b.get('levels', [])):
        time.sleep(1.0)
        try:
            finalize_basket(client, state, cfg, sym, ss, b)
        except Exception as e:
            print(f"    ⚠ pencatatan hasil {sym} gagal: {e}")
    ss['basket'] = None


def basket_fill_totals(fills, symbol, since_ms):
    """Jumlahkan gross PnL & fee HANYA dari fill simbol ini sejak basket dibuat.
    Return (gross, fees, n_fills). Fill simbol lain (basket paralel) diabaikan."""
    gross, fees, n = 0.0, 0.0, 0
    seen = set()
    for f in fills or []:
        sym = f.get('symbol')
        if sym and sym != symbol:
            continue
        if int(_f(f.get('createdTime'))) < since_ms:
            continue
        key = f.get('execId') or f.get('tradeId')
        if key:
            if key in seen:
                continue
            seen.add(key)
        gross += _f(f.get('execPnl'))
        fees += sum(_f(d.get('fee')) for d in (f.get('feeDetail') or []) if isinstance(d, dict))
        n += 1
    return gross, fees, n


def finalize_basket(client, state, cfg, symbol, ss, b):
    """Posisi sudah flat: batalkan sisa order, hitung hasil, catat, pasang cooldown."""
    try:
        client.cancel_ours(symbol)
    except Exception:
        pass
    if b.get('sl_order_id'):
        try:
            client.cancel_strategy_order(b['sl_order_id'])
        except Exception:
            pass
    tp_filled = False
    try:
        for h in client.get_history_orders(symbol, limit=100):
            if (h.get('orderId') == b.get('tp_order_id') or h.get('clientOid') == b.get('tp_coid')) \
                    and b.get('tp_coid') and _f(h.get('cumExecQty')) > 0:
                tp_filled = True
                break
    except Exception:
        pass
    gross, fees, n_fills = 0.0, 0.0, 0
    try:
        gross, fees, n_fills = basket_fill_totals(
            client.get_fills(symbol, limit=100, start_ms=b['created_ms']), symbol, b['created_ms'])
    except Exception as e:
        print(f"    ⚠ fills gagal dibaca: {e}")
    if not n_fills and not b.get('avg'):
        # tidak ada fill & tidak pernah ada posisi → bukan trade, jangan dihitung
        print(f"    ⚪ {symbol}: basket tanpa fill/posisi — dibersihkan tanpa statistik")
        log_journal({'event': 'basket_dropped', 'symbol': symbol})
        ss['basket'] = None
        ss['sig'] = None
        return
    ss['last_close_ms'] = client.now_ms()
    if n_fills and b.get('levels'):      # terisi & tertutup di antara dua siklus
        record_l1(b, 'market' if b.get('entry_taker') else 'maker')
    if n_fills:
        net, src = gross - fees, 'fills'
    else:
        px = b['tp_price'] if tp_filled and b.get('tp_price') else b['sl']
        net = (sgn_of(bside(b)) * (b['avg'] - px) * b['pos_qty']
               - px * b['pos_qty'] * fee_roundtrip_pct(cfg, _taker_frac(b)))
        src = 'estimasi'
    reason = 'tp' if tp_filled else (b.get('closing_reason') or 'sl')
    if not tp_filled and not b.get('closing_reason') and b.get('sl_be'):
        reason = 'be_stop'
    elif not tp_filled and not b.get('closing_reason') and net > 0:
        reason = 'tp'
               # riwayat order tidak terbaca tapi hasilnya untung
    filled = sum(1 for lv in b['levels'] if lv['state'] in ('gone', 'partial'))
    hold_bars = (time.time() - (b['opened_ts'] or time.time())) / bar_seconds(cfg)

    st = state.setdefault('stats', {'trades': 0, 'wins': 0, 'losses': 0, 'pnl': 0.0, 'sl': 0})
    st['trades'] += 1
    st['pnl'] = round(st['pnl'] + net, 6)
    st['wins' if net > 0 else 'losses'] += 1
    bar_s = bar_seconds(cfg)
    if reason == 'tp':
        state['consec_sl'] = 0
        ss['cooldown_until'] = time.time() + cfg['tp_cooldown_bars'] * bar_s
    elif reason == 'soft_exit':
        st['soft'] = st.get('soft', 0) + 1
        if net > 0:
            state['consec_sl'] = 0
            ss['cooldown_until'] = time.time() + cfg['tp_cooldown_bars'] * bar_s
        else:
            state['consec_sl'] = state.get('consec_sl', 0) + 1
            ss['cooldown_until'] = time.time() + cfg['sl_cooldown_bars'] * bar_s
            if state['consec_sl'] >= cfg['max_consec_sl']:
                state['entries_blocked_until'] = time.time() + cfg['consec_sl_pause_bars'] * bar_s
                state['consec_sl'] = 0
    elif reason == 'be_stop':
        st['be'] = st.get('be', 0) + 1
        state['consec_sl'] = 0
        ss['cooldown_until'] = time.time() + cfg['tp_cooldown_bars'] * bar_s
    elif reason in MANUAL_REASONS:
        ss['cooldown_until'] = time.time() + cfg['tp_cooldown_bars'] * bar_s
    else:
        st['sl'] += 1
        state['consec_sl'] = state.get('consec_sl', 0) + 1
        ss['cooldown_until'] = time.time() + cfg['sl_cooldown_bars'] * bar_s
        if state['consec_sl'] >= cfg['max_consec_sl']:
            state['entries_blocked_until'] = time.time() + cfg['consec_sl_pause_bars'] * bar_s
            state['consec_sl'] = 0
            telegram_alert(f"{cfg['max_consec_sl']} basket berturut-turut keluar bukan di TP — "
                           f"entry baru dijeda {cfg['consec_sl_pause_bars']} bar", 'WARN')
    if reason not in MANUAL_REASONS:
        record_perf(state, cfg, symbol, net)
    ss['basket'] = None
    ss['sig'] = None
    print(f"    🏁 BASKET {bside(b).upper()} {symbol} selesai ({reason.upper()}): net ${net:+.4f} [{src}] | "
          f"level terisi {filled}/{b['n']} | {hold_bars:.0f} bar")
    log_journal({'event': 'basket_closed', 'symbol': symbol, 'side': bside(b), 'reason': reason, 'net': round(net, 6),
                 'gross': round(gross, 6), 'fees': round(fees, 6), 'source': src,
                 'levels_filled': filled, 'bars': round(hold_bars, 1),
                 'entry_taker': bool(b.get('entry_taker')), 'soft': bool(b.get('soft_since'))})
    telegram_alert(f"Basket {symbol} {reason.upper()}: ${net:+.4f} ({filled}/{b['n']} level, "
                   f"{hold_bars:.0f} bar)", 'OK' if net > 0 else 'WARN')


def _still_has_position(client, symbol, hedge, side):
    """Baca ulang posisi simbol ini. True bila posisi `side` masih ada, atau bila bacaan gagal
    (lebih aman menunda finalisasi daripada membatalkan TP/SL karena data kosong)."""
    try:
        return find_pos(client.get_positions(symbol), symbol, hedge, side) is not None
    except Exception as e:
        print(f"    ⚠ konfirmasi posisi {symbol} gagal ({e}) — finalisasi ditunda")
        return True


def chase_first_level(client, cfg, symbol, b, inst):
    """Hybrid: limit level-1 belum terisi setelah ENTRY_CHASE_SEC → batalkan lalu market.
    Return 'wait' (tetap limit, dicoba lagi siklus berikut), 'filled' (selesai), 'abort'."""
    side = bside(b)
    osd = open_side_of(side)
    lv = b['levels'][0]
    try:
        tk = client.get_ticker(symbol)
    except Exception as e:
        print(f"    ⚠ ticker {symbol} gagal ({e}) — limit dipertahankan")
        return 'wait'
    if not tk:
        return 'wait'
    spread = (tk['ask'] - tk['bid']) / tk['last'] * 10_000
    if spread > cfg['max_spread_bps']:
        print(f"    ⏳ {symbol}: spread {spread:.1f} bps terlalu lebar — belum dikejar")
        return 'wait'
    slip = cfg['entry_max_slip_bps'] / 1e4
    if side == 'short':
        px_now, bound = tk['bid'], lv['price'] * (1 - slip)
        too_far, runaway = px_now < bound, 'turun'
    else:
        px_now, bound = tk['ask'], lv['price'] * (1 + slip)
        too_far, runaway = px_now > bound, 'naik'
    if too_far:
        print(f"    ⏳ {symbol}: harga {px_now:.6g} melewati batas {bound:.6g} — harga lari {runaway}, "
              f"tidak dikejar (limit tetap menunggu pantulan)")
        return 'wait'
    try:
        client.cancel_ours(symbol, only_ids={x for x in (lv.get('order_id'), lv.get('client_oid')) if x})
    except Exception as e:
        print(f"    ⚠ batal limit level-1 gagal ({e}) — ditunda")
        return 'wait'
    time.sleep(0.5)
    qty = lv['qty']
    try:
        done = filled_qty(client, symbol, lv)
        if find_pos(client.get_positions(symbol), symbol, client.is_hedge(), side):
            rest = snap_qty(qty - (done or 0.0), inst)
            min_q = _f((inst or {}).get('minOrderQty'))
            if (not done or rest <= 0 or (min_q and rest < min_q)
                    or rest * px_now < min_order_amount(inst)):
                print(f"    🟢 {symbol}: limit level-1 terisi saat dibatalkan — tanpa market")
                return 'filled'
            print(f"    ◐ {symbol}: level-1 terisi sebagian {done:.6g} — market hanya sisanya")
            qty = rest
        elif done:
            return 'wait'               # ada fill tapi posisi belum terbaca → jangan gandakan
    except Exception as e:
        print(f"    ⚠ cek posisi gagal ({e}) — market tidak dikirim, basket dibatalkan demi aman")
        return 'abort'
    r = exec_market(client, symbol, osd, side, qty, inst, tag='e0')
    if not r:
        print(f"    ❌ {symbol}: fallback market gagal — basket dibatalkan")
        return 'abort'
    lv.update(state='gone', order_id=r['order_id'], client_oid=r['client_oid'], market=True)
    b['entry_taker'], b['taker_qty'] = True, r['qty']
    print(f"    ⚡ {symbol}: limit tipis belum terisi {cfg['entry_chase_sec']} dtk → MARKET {osd.upper()} "
          f"(harga {px_now:.6g})")
    log_journal({'event': 'entry_market_fallback', 'symbol': symbol, 'side': side, 'px': px_now,
                 'limit_price': lv['price'], 'qty': r['qty']})
    return 'filled'


def soft_exit_step(client, cfg, symbol, b, sig, now):
    """Posisi sudah terisi tetapi rezim HTF berbalik. Return True bila posisi ditutup market."""
    mode = cfg['soft_exit']
    if mode == 'off':
        b.pop('soft_since', None)
        return False
    side = bside(b)
    if sig and sig.get('regime') not in (None, 'rezim_n/a'):      # data rezim gagal → status dipertahankan
        rdir = sig.get('regime_dir')
        against = rdir == opp_side(side) or (rdir is None and cfg['soft_exit_on_neutral'])
        if against and not b.get('soft_since'):
            b['soft_since'] = now
            print(f"    🟠 {symbol}: rezim HTF tidak lagi {side} — soft exit ({mode})")
            log_journal({'event': 'soft_exit_armed', 'symbol': symbol, 'side': side,
                         'mode': mode, 'regime': sig.get('regime')})
            telegram_alert(f"{symbol} {side.upper()}: rezim berbalik, soft exit ({mode})", 'WARN')
            cancel_pending_levels(client, symbol, b, 'soft exit')
        elif rdir == side and b.get('soft_since'):
            b.pop('soft_since')
            print(f"    🟢 {symbol}: rezim kembali {side} — soft exit dibatalkan")
    since = b.get('soft_since')
    if not since:
        return False
    if mode == 'close' or (mode == 'be_then_close'
                           and now - since >= cfg['soft_exit_bars'] * bar_seconds(cfg)):
        hard_close(client, symbol, b, 'soft_exit')
        # bila penutupan gagal, SL/TP dipasang ulang pada siklus berikutnya
        b.update(sl_order_id=None, sl_coid=None, tp_order_id=None, tp_coid=None, tp_qty=0.0)
        return True
    return False


def be_stop_step(client, cfg, symbol, b, pos, inst):
    """Floating profit >= BE_PROFIT_ATR × ATR → SL dipindah ke harga rata-rata + biaya (sekali saja)."""
    if not cfg['be_profit_atr'] or b.get('sl_be'):
        return
    side, mark, avg = bside(b), pos['mark'], pos['avg']
    sg = sgn_of(side)
    if mark <= 0 or avg <= 0 or sg * (avg - mark) < cfg['be_profit_atr'] * b['atr']:
        return
    entry_fee = (cfg['maker_bps'] + _taker_frac(b, pos['qty']) * (cfg['taker_bps'] - cfg['maker_bps'])) / 1e4
    new_sl = snap_price(avg * (1 - sg * (entry_fee + sl_cost_pct(cfg) + cfg['be_extra_pct'])), inst)
    if sg * (new_sl - mark) <= 0.1 * b['atr']:       # terlalu dekat harga sekarang → langsung kena
        return
    if b.get('sl_order_id'):
        try:
            client.cancel_strategy_order(b['sl_order_id'])
        except Exception as e:
            print(f"    ⚠ SL lama {symbol} gagal dibatalkan ({e}) — break-even ditunda")
            return
    cancel_pending_levels(client, symbol, b, 'SL pindah ke break-even')
    b.update(sl=new_sl, sl_be=True, sl_order_id=None, sl_coid=None, sl_fail=0, sl_replaced=0)
    print(f"    🔒 {symbol}: SL dipindah ke break-even @ {new_sl:.6g}")
    log_journal({'event': 'sl_breakeven', 'symbol': symbol, 'side': side, 'sl': new_sl, 'mark': mark})


def record_l1(b, outcome):
    """Catat SEKALI nasib order level-1: 'maker' | 'market' | 'miss'."""
    if b.get('l1_logged') or b.get('entry_mode') not in ('hybrid', 'limit_near', 'limit_far'):
        return
    b['l1_logged'] = True
    log_journal({'event': 'l1_outcome', 'symbol': b.get('symbol'), 'side': bside(b),
                 'entry_mode': b['entry_mode'], 'outcome': outcome,
                 'wait_sec': round(time.time() - b['created_ts'], 1),
                 'chase_sec': CFG['entry_chase_sec'], 'poll_sec': CFG['poll_interval_sec']})


def sync_basket(client, state, cfg, symbol, ss, inst, orders, positions, sig):
    """Satu siklus pengelolaan basket. Kebenaran = posisi & order di exchange."""
    b = ss['basket']
    side = bside(b)
    b['side'] = side
    sg = sgn_of(side)
    now = time.time()
    hedge = client.is_hedge()
    open_ids = {o.get('orderId') for o in orders if o.get('orderId')}
    open_coids = {o.get('clientOid') for o in orders if o.get('clientOid')}

    # order hantu: milik bot (prefix bt) tapi tidak dikenal basket → batalkan
    known = _basket_known_ids(b)
    ghosts = [o for o in orders if str(o.get('clientOid') or '').startswith(OID_PREFIX)
              and o.get('orderId') not in known and o.get('clientOid') not in known]
    for o in ghosts:
        print(f"    👻 order hantu {symbol} {o.get('orderId')} dibatalkan")
        try:
            client.cancel_order(symbol, o.get('orderId'))
        except RuntimeError:
            pass

    for lv in b['levels']:
        if lv['state'] == 'pending' and lv['order_id'] not in open_ids \
                and lv['client_oid'] not in open_coids:
            lv['state'] = 'gone'
                           # terisi (atau dibatalkan dari luar)

    # alasan membatalkan level yang BELUM terisi karena kondisi melawan basket
    def adverse_reason():
        if not sig:
            return None
        if sig['shock']:
            return 'gejolak pasar'
        if sig.get('hard_adverse'):
            return f"tren {'turun' if side == 'long' else 'naik'} kuat terkonfirmasi"
        if sig.get('regime_dir') == opp_side(side):
            return 'rezim HTF berbalik arah'
        return None

    pos = find_pos(positions, symbol, hedge, side)
    if pos:
        if b['phase'] == 'pending':
            b['phase'], b['opened_ts'] = 'open', now
            record_l1(b, 'market' if b.get('entry_taker') else 'maker')
            print(f"    🟢 {side.upper()} {symbol} terisi @ {pos['avg']:.6g} qty={pos['qty']:.6g}")
            rep_liq = liq_report(pos, b, cfg)
            if rep_liq:
                print(f"    ℹ jarak likuidasi nyata {rep_liq['real']:.2%} (asumsi rencana {rep_liq['planned']:.2%}, "
                      f"lev {cfg['leverage']}x) | jarak SL {rep_liq['sl_dist']:.2%}")
                if rep_liq['tight'] or rep_liq['sl_unsafe']:
                    ss['liq_tight_until'] = now + 24 * 3600
                    log_journal({'event': 'liq_tight', 'symbol': symbol, **{k: round(v, 5) if isinstance(v, float) else v
                                                                          for k, v in rep_liq.items()}})
                    telegram_alert(f"{symbol}: likuidasi nyata {rep_liq['real']:.2%} lebih dekat dari rencana "
                                   f"{rep_liq['planned']:.2%} — simbol dilewati 24 jam", 'WARN')
                    if rep_liq['sl_unsafe']:
                        cancel_pending_levels(client, symbol, b, 'SL terlalu dekat likuidasi nyata')
        b['pos_qty'], b['avg'] = pos['qty'], pos['avg'] or b['avg']

        mark = pos['mark']
        soft_px = b['sl'] if b['sl_soft'] or b.get('sl_be') else b['sl'] + sg * 0.3 * b['atr']
               # cadangan SL exchange (short: di atas SL, long: di bawah SL)
        if mark > 0 and sg * (mark - soft_px) >= 0:
            print(f"    🔴 SL software {side.upper()} {symbol}: mark {mark:.6g} menembus {soft_px:.6g}")
            hard_close(client, symbol, b, 'sl')
            return
        if near_liquidation(pos, mark, cfg):
            print(f"    🚨 {symbol} dekat likuidasi ({pos['liq']:.6g})")
            telegram_alert(f"{side.upper()} {symbol} dekat likuidasi — posisi ditutup", 'CRIT')
            hard_close(client, symbol, b, 'dekat_likuidasi')
            return
        if soft_exit_step(client, cfg, symbol, b, sig, now):
            return
        be_stop_step(client, cfg, symbol, b, pos, inst)
        ensure_sl(client, cfg, symbol, b, now)
        ensure_tp(client, cfg, symbol, b, pos, open_ids, open_coids, inst, now)
        if any(lv['state'] == 'pending' for lv in b['levels']):
            why = adverse_reason()
            if why:
                cancel_pending_levels(client, symbol, b, why)
        return

    if b['phase'] == 'open':
        if _still_has_position(client, symbol, hedge, side):
            return
        finalize_basket(client, state, cfg, symbol, ss, b)
        return

    # masih menunggu entry pertama
    if not any(lv['state'] == 'pending' for lv in b['levels']):
        if any(lv['state'] in ('gone', 'partial') for lv in b['levels']):
            # level terisi lalu posisi sudah tertutup di antara dua siklus → catat hasilnya
            if _still_has_position(client, symbol, hedge, side):
                return
            finalize_basket(client, state, cfg, symbol, ss, b)
            return
        print(f"    ⚪ {symbol}: semua order hilang tanpa posisi — basket dibersihkan")
        ss['basket'] = None
        return
    age = (now - b['created_ts']) / bar_seconds(cfg)
    why = None
    if age >= cfg['entry_ttl_bars']:
        why = f'tidak terisi {age:.0f} bar'
    elif adverse_reason():
        why = adverse_reason()
    elif sig and sg * (sig['price'] - b['first_price']) < -cfg['entry_drift_atr'] * b['atr']:
        why = f"harga sudah {'turun' if side == 'short' else 'naik'} jauh dari level-1"
    if why:
        cancel_pending_levels(client, symbol, b, why)
        if has_fill(client, symbol, b):
            return                      # dikelola / dicatat pada siklus berikutnya
        record_l1(b, 'miss')
        ss['basket'] = None
        ss['cooldown_until'] = now + cfg['tp_cooldown_bars'] * bar_seconds(cfg)
        return
    if (b.get('entry_mode') == 'hybrid' and not b.get('chase_done')
            and now >= b.get('chase_after_ts', 0) and b['levels'][0]['state'] == 'pending'):
        res = chase_first_level(client, cfg, symbol, b, inst)
        if res in ('filled', 'abort'):
            b['chase_done'] = True
        if res == 'abort':
            cancel_pending_levels(client, symbol, b, 'fallback market gagal')
            if has_fill(client, symbol, b):
                return
            record_l1(b, 'miss')
            ss['basket'] = None
            ss['cooldown_until'] = now + cfg['tp_cooldown_bars'] * bar_seconds(cfg)


def adopt_position(client, cfg, symbol, pos, inst, since_ms=None, side='short'):
    """Posisi ada di simbol milik bot tapi basket hilang (state rusak) → buat basket pengelola."""
    sg = sgn_of(side)
    try:
        sig = fetch_signal(client, cfg, symbol, None, force=True, side=side)
        atr = sig['atr'] if sig else pos['avg'] * 0.005
    except Exception:
        atr = pos['avg'] * 0.005
    sl = pos['avg'] + sg * (cfg['grid_first_offset_atr'] + sum(cfg['grid_steps'] or [cfg['grid_spacing_atr']] * (cfg['grid_orders'] - 1))
                            + cfg['sl_buffer_atr']) * atr
    print(f"    🔗 {side.upper()} {symbol}: posisi tanpa basket diadopsi (avg {pos['avg']:.6g}, SL {sl:.6g})")
    telegram_alert(f"Posisi {side.upper()} {symbol} diadopsi tanpa basket (SL {sl:.6g})", 'WARN')
    return {'symbol': symbol, 'side': side, 'created_ts': time.time(),
            'created_ms': max(client.now_ms() - 3_600_000, int(since_ms or 0)),
            'atr': atr, 'sl': snap_price(sl, inst), 'n': 1, 'max_loss': 0.0, 'levels': [],
            'phase': 'open', 'opened_ts': time.time(), 'avg': pos['avg'], 'pos_qty': pos['qty'],
            'tp_order_id': None, 'tp_coid': None, 'tp_price': None, 'tp_qty': 0.0, 'be': False,
            'sl_order_id': None, 'sl_coid': None, 'sl_fail': 0, 'sl_soft': False,
            'sl_replaced': 0, 'sl_checked_ts': 0, 'first_price': pos['avg']}


# ═══════════════════════════════════════════════════════════════
# PENGAMAN & LAPORAN
# ═══════════════════════════════════════════════════════════════
def update_daily_stats(state, equity, cfg):
    """True bila batas rugi harian BARU saja tercapai."""
    today = datetime.now().date().isoformat()
    d = state.get('daily') or {}
    if d.get('date') != today:
        state['daily'] = d = {'date': today, 'start_equity': equity, 'report_sent': False}
        state['daily_blocked'] = False
    if d['start_equity'] > 0 and not state.get('daily_blocked'):
        pnl = (equity - d['start_equity']) / d['start_equity']
        if pnl <= -cfg['daily_loss_limit']:
            state['daily_blocked'] = True
            print(f"  🚨 BATAS RUGI HARIAN {pnl:.2%} — entry baru dihentikan sampai besok")
            log_journal({'event': 'daily_limit', 'pnl_pct': pnl})
            telegram_alert(f"Batas rugi harian tercapai ({pnl:+.2%}). Aksi: {cfg['daily_action']}", 'CRIT')
            return True
    return False


def entries_allowed(state, cfg):
    if state.get('daily_blocked'):
        return False, 'batas rugi harian'
    until = state.get('entries_blocked_until', 0)
    if time.time() < until:
        return False, f'dijeda setelah SL beruntun ({int(until - time.time())}s)'
    return True, 'ok'


def close_all_bot(client, state, reason, dry_run):
    """Tutup semua basket milik bot (posisi + order). Dipakai kill-switch / aksi harian."""
    for sym in list(basket_symbols(state)):
        ss = sym_state_of(state, sym)
        print(f"  🔴 tutup {sym} ({reason})")
        if not dry_run:
            hard_close(client, sym, ss['basket'], reason)
            settle_closed_basket(client, state, CFG, sym, ss)
        ss['basket'] = None
        ss['cooldown_until'] = time.time() + cfg_cool(reason)


def cfg_cool(_reason):
    return CFG['sl_cooldown_bars'] * bar_seconds()


def maybe_send_daily_report(state, cfg):
    now = datetime.now()
    d = state.get('daily') or {}
    if not d or d.get('report_sent') or now.hour < cfg['daily_report_hour']:
        return
    st = state.get('stats') or {}
    eq = state.get('last_equity', 0)
    telegram_alert(f"LAPORAN {d['date']}\nEquity ${d['start_equity']:.2f} → ${eq:.2f} "
                   f"({(eq - d['start_equity']):+.2f})\nTotal basket {st.get('trades', 0)} | "
                   f"TP {st.get('wins', 0)} | rugi {st.get('losses', 0)} | SL {st.get('sl', 0)}", 'INFO')
    d['report_sent'] = True


def maybe_send_heartbeat(state, cfg):
    now = time.time()
    if now - state.get('last_heartbeat', 0) < cfg['heartbeat_interval_sec']:
        return
    st = state.get('stats') or {}
    telegram_alert(f"Heartbeat | equity ${state.get('last_equity', 0):.2f} | "
                   f"basket aktif {len(basket_symbols(state))} | selesai {st.get('trades', 0)} | "
                   f"PnL ${st.get('pnl', 0):+.4f}", 'INFO')
    state['last_heartbeat'] = now


def display_status(client, state):
    print("\n  Basket aktif:")
    syms = basket_symbols(state)
    if not syms:
        print("    (tidak ada)")
    for s in syms:
        b = state['sym_state'][s]['basket']
        pend = sum(1 for lv in b['levels'] if lv['state'] == 'pending')
        print(f"    {s:12s} {bside(b).upper():5s} fase={b['phase']:7s} avg={b['avg']:.6g} qty={b['pos_qty']:.6g} "
              f"TP={b['tp_price'] or '-'} SL={b['sl']:.6g}{' (software)' if b['sl_soft'] else ''} "
              f"order menunggu={pend}")
    st = state.get('stats') or {}
    if st:
        wr = st['wins'] / st['trades'] * 100 if st.get('trades') else 0
        print(f"  Riwayat: {st['trades']} basket | menang {wr:.0f}% | SL {st['sl']} | PnL ${st['pnl']:+.4f}")


# ═══════════════════════════════════════════════════════════════
# REKONSILIASI state vs exchange (berkala)
# ═══════════════════════════════════════════════════════════════
def reconcile(client, state, cfg):
    """Periksa menyeluruh state internal vs posisi + order + SL nyata. Return daftar temuan,
    atau None bila data tidak lengkap (tidak ada tindakan). Posisi/order manual tidak disentuh."""
    try:
        orders = client.get_open_orders()
        strategies = client.get_unfilled_strategy_orders()
        positions = client.get_positions()
    except Exception as e:
        print(f"  ⚠ rekonsiliasi ditunda ({e})")
        return None
    hedge, now, found = client.is_hedge(), time.time(), []

    def note(symbol, kind, detail):
        found.append((symbol, kind, detail))
        print(f"  🔍 REKON {symbol}: {detail}")
        log_journal({'event': 'reconcile', 'symbol': symbol, 'kind': kind, 'detail': detail})

    def cancel(fn, *args):
        try:
            fn(*args)
        except Exception as e:
            print(f"    ⚠ batal gagal: {e}")

    for sym in basket_symbols(state):
        b = state['sym_state'][sym]['basket']
        side = bside(b)
        # 1) level dianggap batal tetapi order-nya masih hidup (cancel pernah gagal)
        dead = {x for lv in b['levels'] if lv['state'] in ('cancelled', 'partial')
                for x in (lv.get('order_id'), lv.get('client_oid')) if x}
        for o in orders:
            if o.get('symbol') == sym and (o.get('orderId') in dead or o.get('clientOid') in dead):
                note(sym, 'zombie_order', f"order {o.get('orderId')} seharusnya batal — dibatalkan")
                cancel(client.cancel_order, sym, o.get('orderId'))
        if b['phase'] != 'open':
            continue
        pos = find_pos(positions, sym, hedge, side)
        if not pos:
            note(sym, 'no_position', 'state mencatat posisi, exchange flat — dicatat pada siklus berikutnya')
            continue
        # 2) qty posisi melebihi rencana (tambahan manual / order ganda)
        planned = sum(lv['qty'] for lv in b['levels'])
        if planned and pos['qty'] > planned * 1.01 and b.get('rec_qty') != pos['qty']:
            b['rec_qty'] = pos['qty']
            note(sym, 'qty_excess', f"posisi {pos['qty']:.6g} > rencana {planned:.6g} — periksa manual")
            telegram_alert(f"{sym}: posisi {pos['qty']:.6g} melebihi rencana {planned:.6g}", 'CRIT')
        # 3) SL exchange hilang (jeda 30 dtk agar SL yang baru dipasang sempat muncul)
        if not b['sl_soft'] and b.get('sl_order_id') and now - b.get('sl_checked_ts', 0) > 30:
            live = {x for o in strategies for x in (o.get('orderId'), o.get('clientOid')) if x}
            if b['sl_order_id'] not in live and b.get('sl_coid') not in live:
                if b['sl_replaced'] < 3:
                    b['sl_order_id'] = None
                    b['sl_replaced'] += 1
                    note(sym, 'sl_missing', 'SL exchange hilang — dipasang ulang')
                    ensure_sl(client, cfg, sym, b, now)
                else:
                    b['sl_soft'] = True
                    note(sym, 'sl_soft', 'SL exchange hilang berulang — beralih ke SL software')
                    telegram_alert(f"{sym}: SL exchange hilang berulang, pakai SL software — awasi!", 'CRIT')

    # 4) simbol tanpa basket: posisi asing hanya dilaporkan, SL sisa milik bot dibatalkan
    active = set(basket_symbols(state))
    held = {p.get('symbol') for p in positions if pos_qty_of(p) > 0}
    seen = set(state.get('rec_foreign', []))
    for sym in sorted(held - active - set(state.get('sym_state', {}))):
        if sym not in seen:
            note(sym, 'foreign_position', 'posisi di luar catatan bot — tidak disentuh')
            telegram_alert(f"{sym}: ada posisi di luar catatan bot, periksa manual", 'WARN')
    state['rec_foreign'] = sorted(held - active - set(state.get('sym_state', {})))
    for o in strategies:
        sym, coid = o.get('symbol'), str(o.get('clientOid') or '')
        if sym and sym not in active and sym not in held and coid.startswith(OID_PREFIX):
            note(sym, 'orphan_sl', f"SL sisa {o.get('orderId')} tanpa posisi — dibatalkan")
            cancel(client.cancel_strategy_order, o.get('orderId'))
    return found


# ═══════════════════════════════════════════════════════════════
# SATU SIKLUS
# ═══════════════════════════════════════════════════════════════
def run_step(client, state, cfg, dry_run):
    kind = 'dry' if dry_run else cfg['mode']
    now = time.time()
    print(f"\n{'═' * 66}\n[{datetime.now():%Y-%m-%d %H:%M:%S}] STEP "
          f"(mode={'DRY' if dry_run else cfg['mode'].upper()})")

    if state.get('run_kind') and state['run_kind'] != kind:
        print(f"  ⚠ state dari mode '{state['run_kind']}' dibuang")
        for k in ('sym_state', 'picked', 'last_scan_ts', 'peak_equity', 'daily', 'stats',
                   'consec_sl', 'daily_blocked', 'entries_blocked_until', 'perf'):
            state.pop(k, None)
    state['run_kind'] = kind

    if client.circuit_is_open():
        print(f"  🚨 CIRCUIT OPEN ({client.circuit_remaining():.0f}s)")
        return state
    if state.get('paused'):
        print("  ⏸  PAUSED")
        return state
    if state.get('halted'):
        print(f"  ⏸  HALTED ({state.get('halted_reason')}) — jalankan --resume setelah dicek")
        return state

    # data akun (order dulu, baru posisi → order yang baru terisi pasti tercermin di posisi)
    try:
        orders_all = client.get_open_orders()
        positions_all = client.get_positions()
    except Exception as e:
        print(f"  ⚠ data akun gagal ({e}) — siklus dilewati (tidak ada keputusan tanpa data)")
        return state
    equity, avail = None, None
    try:
        bal = client.get_balance()
        equity, avail = bal.get('USDT'), bal.get('USDT_available')
    except Exception as e:
        print(f"  ⚠ equity tidak terbaca ({e}) — hanya mengelola posisi, tanpa entry baru")

    if equity:
        state['last_equity'] = equity
        peak = max(state.get('peak_equity', equity), equity)
        state['peak_equity'] = peak
        dd = (equity - peak) / peak if peak > 0 else 0.0
        print(f"  Equity {equity:.2f} | peak {peak:.2f} | DD {dd:.2%} | "
              f"basket aktif {len(basket_symbols(state))}/{cfg['max_symbols']}")
        if dd <= -cfg['max_dd']:
            print(f"  🚨 KILL-SWITCH: drawdown {dd:.2%}")
            close_all_bot(client, state, 'kill_switch_dd', dry_run)
            state['halted'], state['halted_reason'] = True, 'max_dd'
            log_journal({'event': 'killswitch_dd', 'dd': dd})
            telegram_alert(f"KILL-SWITCH drawdown {dd:.2%} — semua basket ditutup, bot berhenti", 'CRIT')
            save_state(state)
            return state
        if update_daily_stats(state, equity, cfg) and cfg['daily_action'] == 'close':
            close_all_bot(client, state, 'batas_harian', dry_run)
        maybe_send_daily_report(state, cfg)
        maybe_send_heartbeat(state, cfg)

    # kelola basket yang ada
    managed = set(basket_symbols(state))
    if not dry_run:
        for symbol in list(managed):
            ss = sym_state_of(state, symbol)
            print(f"\n  ── {symbol} (basket) ──")
            try:
                inst = client.get_instrument(symbol)
                try:
                    sig = fetch_signal(client, cfg, symbol, ss, side=bside(ss['basket']))
                except Exception as e:
                    sig = None
                    print(f"    ⚠ sinyal gagal: {e}")
                sync_basket(client, state, cfg, symbol, ss, inst,
                            [o for o in orders_all if o.get('symbol') == symbol], positions_all, sig)
            except Exception as e:
                print(f"  ❌ {symbol}: {e}")
                log_journal({'event': 'symbol_error', 'symbol': symbol, 'error': str(e)})

        # posisi milik bot tanpa basket → adopsi; order hantu → batalkan
        for symbol in list(state.get('sym_state', {})):
            if symbol in managed:
                continue
            found = find_any_pos(positions_all, symbol, client.is_hedge())
            if found:
                pside, pos = found
                ss = sym_state_of(state, symbol)
                ss['basket'] = adopt_position(client, cfg, symbol, pos, client.get_instrument(symbol),
                                              ss.get('last_close_ms'), pside)
        live_symbols = set(basket_symbols(state))
        for o in orders_all:
            sym = o.get('symbol')
            if (str(o.get('clientOid') or '').startswith(OID_PREFIX)
                    and sym not in live_symbols and sym not in managed):
                print(f"  👻 order hantu {sym} {o.get('orderId')} dibatalkan")
                try:
                    client.cancel_order(sym, o.get('orderId'))
                except RuntimeError:
                    pass

    if not dry_run and cfg['reconcile_sec'] and now - state.get('last_reconcile', 0) >= cfg['reconcile_sec']:
        try:
            res = reconcile(client, state, cfg)
            if res is not None:
                state['last_reconcile'] = now
                if not res:
                    print("\n  🔍 Rekonsiliasi: state cocok dengan exchange")
        except Exception as e:
            print(f"  ⚠ rekonsiliasi error: {e}")
            log_journal({'event': 'reconcile_error', 'error': str(e)})

    # scan + entry
    ok, why = entries_allowed(state, cfg)
    free = cfg['max_symbols'] - len(basket_symbols(state))
    if not ok:
        print(f"\n  ⛔ Entry baru ditahan: {why}")
    elif free <= 0:
        print("\n  Slot basket penuh — tidak scan")
    elif not equity:
        print("\n  Equity tidak diketahui — tidak ada entry")
    else:
        if now - state.get('last_scan_ts', 0) >= cfg['rescan_after_bars'] * bar_seconds(cfg) \
                or dry_run or not state.get('picked'):
            picked, _ = screen_universe(client, cfg, equity)
            state['picked'], state['last_scan_ts'] = rank_by_perf(state, cfg, picked)[:8], now
        if cfg['scanner_only']:
            print("  🔍 SCANNER ONLY — tanpa order")
        else:
            shown = 0
            for sym in rank_by_perf(state, cfg, state.get('picked', [])):
                if free <= 0 or (dry_run and shown >= cfg['max_symbols']):
                    break
                ss = sym_state_of(state, sym)
                if ss.get('basket') or now < ss.get('cooldown_until', 0):
                    continue
                if now < ss.get('liq_tight_until', 0):
                    print(f"\n  ── {sym}: dilewati (likuidasi nyata lebih dekat dari rencana) ──")
                    continue
                print(f"\n  ── {sym} (kandidat) ──")
                try:
                    sig = fetch_signal(client, cfg, sym, ss)
                    if not sig or not sig['ok']:
                        print(f"    ⏭  {sym}: {sig['reason'] if sig else 'data tidak layak'}")
                        continue
                    b = open_basket(client, state, cfg, sym, sig, client.get_instrument(sym),
                                    equity, avail, dry_run)
                    shown += 1
                    if b:
                        ss['basket'] = b
                        free -= 1
                except Exception as e:
                    print(f"  ❌ {sym}: {e}")
                    log_journal({'event': 'symbol_error', 'symbol': sym, 'error': str(e)})

    state['last_run'] = datetime.now().isoformat()
    save_state(state)
    display_status(client, state)
    return state


# ═══════════════════════════════════════════════════════════════
# SHUTDOWN
# ═══════════════════════════════════════════════════════════════
_shutdown_requested = False


def _handle_signal(signum, frame):
    global _shutdown_requested
    print(f"\n⏹  Signal {signum} — berhenti setelah siklus ini")
    _shutdown_requested = True


def graceful_shutdown(client, state, dry_run):
    print("\n  🔄 Shutdown...")
    telegram_alert("Bot berhenti", 'INFO')
    if not dry_run:
        if CFG['flatten_on_shutdown']:
            close_all_bot(client, state, 'shutdown', False)
        else:
                   # posisi tetap dijaga TP+SL di exchange; entry belum terisi ditarik
            for sym in basket_symbols(state):
                b = state['sym_state'][sym]['basket']
                try:
                    cancel_pending_levels(client, sym, b, 'bot berhenti')
                except Exception as e:
                    print(f"    ⚠ {sym}: {e}")
    save_state(state)
    print("  ✅ State tersimpan")


# ═══════════════════════════════════════════════════════════════
# TEST KONEKSI & TEST ORDER
# ═══════════════════════════════════════════════════════════════
def test_connection(client, cfg):
    print("\n[TEST]")
    print(f"  Mode {cfg['mode']} | TF {cfg['granularity']} | modal {cfg['capital_usdt']} USDT | "
          f"lev {cfg['leverage']}x | margin {cfg['margin_mode']}")
    print(f"  Strategi: {cfg['strategy']} | {cfg['grid_orders']} order, bobot {cfg['grid_weights']}, jarak {cfg['grid_spacing_atr']} ATR, "
          f"SL {cfg['sl_buffer_atr']} ATR di luar level terakhir, risiko {cfg['risk_pct']:.1%}/basket")
    ok = True
    try:
        bal = client.get_balance()
        print(f"  Equity: {bal}")
        if not bal.get('USDT'):
            print("  ⚠ equity tidak terbaca")
            ok = False
    except Exception as e:
        print(f"  ❌ balance: {e}")
        ok = False
    try:
        off = client._get_server_offset_ms(force=True)
        print(f"  Selisih jam server: {off:+d} ms" + ("  ⚠ >5s, sinkronkan NTP" if abs(off) > 5000 else ""))
        hm = client.hold_mode(force=True)
        print(f"  Hold mode: {hm} → {'HEDGE' if client.is_hedge() else 'ONE-WAY'}"
              + ("" if client.is_hedge() else "  ⚠ disarankan HEDGE"))
        print(f"  Instruments: {len(client.get_instruments())} pair")
        print(f"  Posisi terbuka di akun: {sum(1 for p in client.get_positions() if pos_qty_of(p) > 0)}")
        client.get_history_orders('BTCUSDT', limit=1)
        client.get_unfilled_strategy_orders()
        print("  ✅ endpoint order/riwayat/strategy terbaca")
    except Exception as e:
        print(f"  ❌ {e}")
        ok = False

    try:
        raw = client.get_candles('BTCUSDT', limit=cfg['candle_limit'])
        candles = closed_only(parse_candles(raw), client.now_ms(), bar_seconds(cfg))
        F = compute_features(candles, cfg)
        reg = fetch_regime(client, cfg, 'BTCUSDT', force=True)
        rdir = reg['dir'] if reg else None
        sig = signal_at(F, F['n'] - 1, cfg, rdir)
        bal_eq = (client.get_balance().get('USDT') or cfg['capital_usdt'])
        budget = bal_eq * cfg['usable_pct'] / cfg['max_symbols']
        print(f"  BTCUSDT {len(candles)} candle tutup | ATR {sig['atr_pct']:.2%} | rezim HTF "
              f"{reg['tf'] if reg else cfg['regime_tf']}: {reg['label'] if reg else 'n/a'} "
              f"(ADX {reg['adx']:.0f}) | arah {rdir or '-'} | {sig['reason']}" if reg else
              f"  BTCUSDT rezim HTF tidak tersedia (data {cfg['regime_tf']} kurang)")
        for sd in ('long', 'short'):
            plan, why = plan_basket(sig['price'], sig['atr'], cfg, bal_eq, budget,
                                    client.get_instrument('BTCUSDT'), side=sd)
            if plan:
                print(f"  Contoh basket BTC {sd.upper()}: {plan['n']} order, margin penuh ${plan['margin_full']:.2f}, "
                      f"rugi maks bila SL ${plan['max_loss']:.2f} ({plan['max_loss'] / bal_eq:.1%} equity)")
            else:
                print(f"  Contoh basket BTC {sd.upper()}: tidak bisa — {why} (normal bila modal kecil; coba --scan)")
    except Exception as e:
        print(f"  ⚠ candle/indikator: {e}")

    rt = fee_roundtrip_pct(cfg)
    print(f"  Biaya pulang-pergi (maker+maker+slip): {rt:.3%} | TP minimum "
          f"{cfg['tp_min_net_pct'] + rt:.3%} dari harga rata-rata")
    rt_t = fee_roundtrip_pct(cfg, 1.0)
    print(f"  Mode entry level-1: {cfg['entry_mode']}"
          f"{' (post-only)' if cfg['entry_post_only'] and cfg['entry_mode'] in ('limit_near', 'hybrid') else ''}"
          f" | bila market: biaya {rt_t:.3%}, TP minimum {cfg['tp_min_net_pct'] + rt_t:.3%}")
    if cfg['mode'] == 'live' and not cfg['confirm_live']:
        print("  ℹ Untuk LIVE set CONFIRM_LIVE=yes di .env")
    print(f"  Telegram: {'OK' if (cfg['telegram_token'] and cfg['telegram_chat_id']) else 'belum diatur'}")
    print(f"\n  {'✅ KONEKSI OK' if ok else '❌ ADA MASALAH'}")
    return ok


def test_order(client, cfg, symbol):
    """Pasang limit kecil JAUH dari harga lalu batalkan, untuk KEDUA arah
    (SELL 5% di atas harga = short, BUY 5% di bawah harga = long) — menguji format order di akun Anda."""
    symbol = symbol.upper()
    inst = client.get_instrument(symbol)
    if not inst:
        print(f"❌ {symbol} tidak ada")
        return False
    last = _f((client.get_tickers_all() and
               next((t for t in client.get_tickers_all() if t.get('symbol') == symbol), {})).get('lastPrice'))
    try:
        client.set_leverage(symbol, cfg['leverage'])
        print("  ✅ set_leverage OK")
    except Exception as e:
        print(f"  ❌ set_leverage: {e}")
        return False
    all_ok = True
    for side in ('short', 'long'):
        osd = open_side_of(side)
        price = snap_price(last * (1.05 if side == 'short' else 0.95), inst)
        qty = snap_qty(max(min_order_amount(inst) * 1.5 / price, _f(inst.get('minOrderQty'))), inst)
        print(f"[TEST-ORDER] {symbol} last={last} → {osd.upper()} limit {qty} @ {price} ({side}, {cfg['mode']}, "
              f"{'hedge' if client.is_hedge() else 'one-way'}, {cfg['margin_mode']})")
        r = exec_order(client, symbol, osd, side, qty, price, inst, tag='z')
        if not r or not r['order_id']:
            print("  ❌ order tidak terpasang")
            all_ok = False
            continue
        time.sleep(1.0)
        seen = any(o.get('orderId') == r['order_id'] for o in client.get_open_orders(symbol))
        print(f"  {'✅' if seen else '❌'} order terlihat di daftar open orders")
        n = client.cancel_ours(symbol, only_ids={r['order_id'], r['client_oid']})
        time.sleep(0.5)
        gone = not any(o.get('orderId') == r['order_id'] for o in client.get_open_orders(symbol))
        print(f"  {'✅' if (n and gone) else '❌'} order dibatalkan")
        ok_po = True
        if cfg['entry_post_only'] and cfg['entry_mode'] in ('limit_near', 'hybrid'):
            r2 = exec_order(client, symbol, osd, side, qty, price, inst, tag='z', tif='post_only')
            if not r2 or not r2['order_id']:
                print("  ❌ order post-only ditolak — periksa nilai timeInForce atau set ENTRY_POST_ONLY=false")
                ok_po = False
            else:
                time.sleep(1.0)
                seen2 = any(o.get('orderId') == r2['order_id'] for o in client.get_open_orders(symbol))
                client.cancel_ours(symbol, only_ids={r2['order_id'], r2['client_oid']})
                print(f"  {'✅' if seen2 else '❌'} order post-only diterima & terlihat")
                ok_po = seen2
        all_ok = all_ok and seen and gone and ok_po
    print("  ℹ SL strategy (tpsl) baru bisa diuji saat posisi pertama terisi — perhatikan log '🛡 SL basket'.")
    return all_ok


def print_fill_report(events):
    ev = [e for e in events if e.get('event') == 'l1_outcome' and e.get('entry_mode') == 'hybrid']
    if not ev:
        print("Fill level-1   : belum ada data (hybrid)")
        return
    n = len(ev)
    fast = sum(1 for e in ev if e['outcome'] == 'maker'
               and e['wait_sec'] <= e['chase_sec'] + e['poll_sec'])
    maker = sum(1 for e in ev if e['outcome'] == 'maker')
    mkt = sum(1 for e in ev if e['outcome'] == 'market')
    print(f"Fill level-1   : {n} percobaan | maker {maker} ({maker / n:.0%}, {fast} dalam jendela chase) | "
          f"market {mkt} ({mkt / n:.0%}) | tidak terisi {n - maker - mkt} ({(n - maker - mkt) / n:.0%})")
    print(f"  Saran BT_MAKER_FILL_PROB = {fast / n:.2f}"
          + ("  (sampel < 30, belum bisa diandalkan)" if n < 30 else ""))


def print_stats():
    if not JOURNAL_FILE.exists():
        print("Belum ada journal.")
        return
    rows, events = [], []
    for line in JOURNAL_FILE.read_text(encoding='utf-8').splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        events.append(e)
        if e.get('event') == 'basket_closed':
            rows.append(e)
    print_fill_report(events)
    if not rows:
        print("Belum ada basket selesai.")
        return
    wins = [r for r in rows if r['net'] > 0]
    loss = [r for r in rows if r['net'] <= 0]
    gp, gl = sum(r['net'] for r in wins), -sum(r['net'] for r in loss)
    print(f"Basket selesai : {len(rows)} | menang {len(wins)} ({len(wins) / len(rows):.0%}) | rugi {len(loss)}")
    print(f"PnL bersih     : ${sum(r['net'] for r in rows):+.4f} | profit factor "
          f"{(gp / gl if gl > 0 else float('inf')):.2f}")
    print(f"Rata-rata menang ${gp / max(len(wins), 1):+.4f} | rata-rata rugi ${-gl / max(len(loss), 1):+.4f}")
    by = {}
    for r in rows:
        d = by.setdefault(r['symbol'], [0, 0.0])
        d[0] += 1
        d[1] += r['net']
    for s, (n, p) in sorted(by.items(), key=lambda x: x[1][1]):
        nets = [r['net'] for r in rows if r['symbol'] == s]
        print(f"  {s:12s} {n:>3} basket  ${p:+.4f}  menang {sum(x > 0 for x in nets) / n:4.0%}  "
              f"PF {profit_factor(nets):.2f}")
    dist = {}
    for r in rows:
        dist[r['levels_filled']] = dist.get(r['levels_filled'], 0) + 1
    print("Level terisi   : " + ", ".join(f"{k} level: {v}×" for k, v in sorted(dist.items())))


# ═══════════════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════════════
def main():
    p = argparse.ArgumentParser(description=f'Bot-Tree v{VERSION}')
    p.add_argument('--test', action='store_true')
    p.add_argument('--test-order', metavar='SYMBOL')
    p.add_argument('--test-telegram', action='store_true')
    p.add_argument('--scan', action='store_true')
    p.add_argument('--once', action='store_true')
    p.add_argument('--loop', action='store_true')
    p.add_argument('--status', action='store_true')
    p.add_argument('--stats', action='store_true')
    p.add_argument('--pause', action='store_true')
    p.add_argument('--resume', action='store_true')
    p.add_argument('--close-all', action='store_true')
    p.add_argument('--everything', action='store_true', help='dengan --close-all: tutup SEMUA posisi akun')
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
        CFG['mode'], dry_run = 'live', False
    elif args.demo:
        CFG['mode'], dry_run = 'demo', False
    elif args.dry_run:
        dry_run = True
    else:
        dry_run = not (args.close_all or args.once or args.loop)
               # tanpa flag: ikut MODE di .env
    print(f"MODE: {'DRY-RUN' if dry_run else CFG['mode'].upper()}"
          f"{' (data dari ' + CFG['mode'] + ')' if dry_run else ''}")

    if not dry_run and CFG['mode'] == 'live' and (args.once or args.loop or args.close_all) \
            and not CFG['confirm_live']:
        print("⛔ LIVE ditolak: set CONFIRM_LIVE=yes di .env setelah demo stabil.")
        sys.exit(1)
    if not dry_run and CFG['mode'] == 'live' and (args.once or args.loop):
        problems = live_risk_problem(CFG)
        if problems:
            print("⛔ LIVE ditolak — pengaturan terlalu berisiko:")
            for p_ in problems:
                print(f"   • {p_}")
            print("   Turunkan nilainya, atau set ALLOW_HIGH_RISK=yes bila Anda sadar risikonya.")
            sys.exit(1)

    if args.test_telegram:
        sys.exit(0 if telegram_test() else 1)

    if args.stats:
        print_stats()
        sys.exit(0)

    if args.reset:
        removed = []
        for k in ([explicit] if explicit else list(STATE_KINDS)):
            for suffix in ('.json', '.json.bak', '.json.tmp'):
                f = Path(f'bot_state_{k}{suffix}')
                if f.exists():
                    f.unlink()
                    removed.append(f.name)
        print(f"🗑  reset: {', '.join(removed) if removed else '(kosong)'}")
        sys.exit(0)

    CFG['api_key'], CFG['secret'], CFG['passphrase'] = credentials_for(CFG['mode'])
    if not (CFG['api_key'] and CFG['secret'] and CFG['passphrase']):
        print("❌ Kredensial belum lengkap di .env")
        sys.exit(1)
    client = BitgetClient(CFG)
    run_kind = 'dry' if dry_run else CFG['mode']
    control_kind = explicit or CFG['mode']

    if args.test:
        sys.exit(0 if test_connection(client, CFG) else 1)
    if args.test_order:
        sys.exit(0 if test_order(client, CFG, args.test_order) else 1)
    if args.scan:
        bal = client.get_balance().get('USDT') or CFG['capital_usdt']
        picked, _ = screen_universe(client, CFG, bal)
        sys.exit(0 if picked else 1)

    if args.status:
        use_state_file(control_kind)
        st = load_state()
        print(f"(state: {STATE_FILE.name}) halted={st.get('halted', False)} paused={st.get('paused', False)}")
        display_status(client, st)
        for pz in client.get_positions():
            if pos_qty_of(pz) > 0:
                print(f"  posisi {pz.get('symbol')} {pos_side_of(pz)} qty={pos_qty_of(pz)} "
                      f"avg={pz.get('avgPrice')} uPnL={pz.get('unrealisedPnl')}")
        sys.exit(0)

    if args.pause or args.resume:
        use_state_file(control_kind)
        st = load_state()
        st['paused'] = bool(args.pause)
        if args.resume:
            st['halted'], st['halted_reason'] = False, None
            client.telemetry['consec_errors'], client.circuit_open_until = 0, 0.0
        save_state(st)
        print(f"{'⏸  PAUSED' if args.pause else '▶️  RESUMED'} ({STATE_FILE.name})")
        sys.exit(0)

    if args.close_all:
        use_state_file(CFG['mode'] if not dry_run else run_kind)
        st = load_state()
        positions = [x for x in client.get_positions() if pos_qty_of(x) > 0]
        orders = client.get_open_orders()
        mine = set(st.get('sym_state', {})) | {o.get('symbol') for o in orders
                                               if str(o.get('clientOid') or '').startswith(OID_PREFIX)}
        syms = sorted({x.get('symbol') for x in positions} if args.everything
                      else {x.get('symbol') for x in positions if x.get('symbol') in mine} | mine)
        print(f"  Menutup {len(syms)} simbol ({'SEMUA posisi akun' if args.everything else 'milik bot'}): {syms}")
        for sym in syms:
            if dry_run:
                print(f"  [DRY] tutup {sym}")
                continue
            b = (st.get('sym_state', {}).get(sym) or {}).get('basket')
            if args.everything:
                try:
                    client.cancel_ours(sym)
                except Exception:
                    pass
                for x in positions:
                    if x.get('symbol') == sym:
                        try:
                            client.close_position(sym, pos_side_of(x) or 'short')
                        except Exception as e:
                            print(f"    ⚠ {sym}: {e}")
            else:
                hard_close(client, sym, b, 'close_all')
            if b is not None:
                b.setdefault('closing_reason', 'close_all')
            settle_closed_basket(client, st, CFG, sym, st.setdefault('sym_state', {}).setdefault(sym, {}))
            (st.setdefault('sym_state', {}).setdefault(sym, {}))['basket'] = None
        save_state(st)
        print("✅ selesai")
        sys.exit(0)

    use_state_file(run_kind)
    if (args.once or args.loop) and not dry_run:
        acquire_lock(run_kind)
    state = load_state()

    if args.once:
        run_step(client, state, CFG, dry_run)
        print("\n✅ Selesai (--once)")
    elif args.loop:
        print(f"\n🔁 Loop tiap {CFG['poll_interval_sec']}s (Ctrl+C untuk berhenti)")
        signal.signal(signal.SIGINT, _handle_signal)
        signal.signal(signal.SIGTERM, _handle_signal)
        if CFG['mode'] == 'live' and not dry_run:
            print_live_banner(client, CFG)
        telegram_alert(f"Bot v{VERSION} mulai | {'DRY' if dry_run else CFG['mode'].upper()} | "
                       f"equity ${state.get('last_equity', 0):.2f}", 'INFO')
        try:
            while not _shutdown_requested:
                try:
                    state = run_step(client, state, CFG, dry_run)
                    if state.get('halted') and str(state.get('halted_reason')) == 'max_dd':
                        print("⏹  Loop berhenti — kill-switch drawdown")
                        break
                except Exception as e:
                    print(f"  ❌ error siklus: {e}")
                    log_journal({'event': 'loop_error', 'error': str(e)})
                    telegram_alert(f"Error siklus: {e}", 'WARN')
                for _ in range(CFG['poll_interval_sec']):
                    if _shutdown_requested:
                        break
                    time.sleep(1)
        except KeyboardInterrupt:
            pass
        graceful_shutdown(client, state, dry_run)
    else:
        p.error('Pilih salah satu: --test | --test-order SYMBOL | --scan | --once | --loop | '
                '--status | --stats | --pause | --resume | --close-all | --reset')


if __name__ == '__main__':
    main()
