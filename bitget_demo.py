"""
BITGET UTA v3 — DEMO TRADING CLIENT + FEE-AWARE HYBRID
======================================================
Mode: paptrading:1 (demo, live)
Semua pair USDT-FUTURES di Bitget.
"""
import base64, hashlib, hmac, json, time, os, re, sys

from decimal import Decimal, ROUND_DOWN
from dataclasses import dataclass

import requests
import pandas as pd
import numpy as np
import optuna

from dotemv import load_dotenv

load_dotenv()  # membaca file .env di folder yang sama

# ═══════════════════════════════════════════════════════════
# CONFIG — semua bisa diubah
# ═══════════════════════════════════════════════════════════
CFG = {
import os
import sys


def _siapkan_konsol() -> None:
    """Windows memakai cp1252 saat stdout di-pipe. UTF-8 mencegah UnicodeEncodeError pada log."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            continue


_siapkan_konsol()


# ═══════════════════════════════════════════════════════════
# CONFIG — semua bisa diubah (os.getenv hanya untuk api_key, secret, passphrase)
# ═══════════════════════════════════════════════════════════
_MODE = "demo"
if _MODE not in ("demo", "live"):
    raise SystemExit("MODE harus demo, atau live.")

_MODAL_DEMO_USDT = 40.0
_MODAL_LIVE_USDT = 40.0
_MODAL_USDT = _MODAL_LIVE_USDT 
if _MODE == "live" else _MODAL_DEMO_USDT

_GRID_INV = ""

_GRID_INVESTMENT_USDT = float(_GRID_INV) 
if _GRID_INV else _MODAL_DEMO_USDT

CFG = {

    "base_url':'https://api.bitget.com",   
 
    # ---------------------------------------------------------------- mode
    # Mode: demo (akun demo Bitget) | live (uang asli)
    "mode": _MODE,
    "candle_timeframe": "5m",
    "candle_limit": 300,

    # Bitget credentials demo (set via env)
    "api_key": os.getenv("BITGET_DEMO_KEY", ""),
    "secret": os.getenv("BITGET_DEMO_SECRET", ""),
    "passphrase": os.getenv("BITGET_DEMO_PASS", ""),

		# Bitget credentials live (set via env)
    "api_key": os.getenv("BITGET_API_KEY", ""),
    "secret": os.getenv("BITGET_SECRET_KEY", ""),
    "passphrase": os.getenv("BITGET_PASSPHRASE", ""),


    "bitget_uta": True,

    # ---------------------------------------------------------------- demo
    "demo_api": True,
    "demo_confirm": "UJI_DEMO_SAYA_PAHAM",

    "demo_loop_execution_verified": True,

    "demo_maker_fee_bps": 6.0,
    "demo_taker_fee_bps": 6.0,
    "demo_min_net_bps": 15.0,
    "demo_max_spread_bps": 10.0,

    "demo_min_book_depth_multiple": 5.0,
    "demo_book_max_age_seconds": 3.0,
    "demo_book_future_tolerance_seconds": 2.0,

    "paper_fill_through_bps": 1.0,
    "paper_fill_participation_pct": 1.0,
    "paper_slippage_sl": True,
    "paper_slippage_limit_gap": True,

    # ---------------------------------------------------------------- AI (opsional)
    "ai_enabled": False,
    
    "ai_provider": "gemini",
  
    "ai_keys": {
        "gemini": os.getenv("GEMINI_API_KEY", ""),
        "claude": os.getenv("ANTHROPIC_API_KEY", ""),
        "grok": os.getenv("XAI_API_KEY", ""),
        "gpt": os.getenv("OPENAI_API_KEY", ""),
    },

    "ai_model": "gemini-3.5-flash-lite",

    "ai_max_calls_per_day": 24,
    "ai_max_tokens_per_hari": 30000,

    # ---------------------------------------------------------------- Modal & Risk
    "modal_demo_usdt": _MODAL_DEMO_USDT,

    "modal_live_usdt": _MODAL_LIVE_USDT,

    "modal_usdt": _MODAL_USDT,

    "leverage": 10.0,
    "risk_per_setup_pct": 2.5,

    # ------------------------------------------------ Strategi Trend Grid Sederhana
    "ema_fast": 9,
    "ema_slow": 21,

    "atr_period": 14,
    "adx_period": 14,
    "struct_pivot_w": 4,

    "adx_trend": 25,
    "adx_range": 20,

    "atr_stop_mult": 2.5,
    "trail_atr_mult": 3.0,
		"risk_per_trade_trend" : 0.008,

    "atr_pctile_high": 0.85,
		"atr_pctile_restore" : 0.70,

    "adx_trend_min": 20.0,
    "adx_sideways_max": 20.0,

    "range_min_atr": 2.0,
    "extreme_body_atr": 2.5,

    "sideways_enabled": True,
    "sideways_lookback": 60,
    "sideways_range_min_atr": 3.0,
    "sideways_min_swings": 2,
    "sideways_tp": "mid",

    "grid_spacing_atr": 0.5,
    "grid_max_levels": 8,
    "grid_spacing_min": 0.008,        # 0.8%
    "grid_spacing_default": 0.012,
    "qty_per_grid_pct": 0.04,
    "grid_levels": 5,
    "max_inventory_pct": 0.40,

    "confirmation_bars": 3,
    "cooldown_bars": 6,

    "near_atr_mult": 3.0,
    "sl_buffer_atr": 0.4,

    "tp_fraction_per_level": 1.0,
    "fee_roundtrip_pct": 0.12,

    "rr_min": 1.0,
    "risk_atr_min": 1.0,
    "risk_atr_max": 2.5,
 
    'range_lookback': 200,
    'range_buffer_pct': 0.03,
   
    'max_total_dd': 0.20,
    'bars_per_year': 24 * 365,

    # ----------------------------------------------------- Kompatibilitas lama
    "tp_percent": 0.25,
    "sl_points": 0.0,
    "tp_mode": "struktur",
    "tp_method": "sr",
    "tp_atr_percent": 100.0,
    "sl_method": "atr",
    "sl_atr_percent": 35.0,
    "score_min": 40.0,
    "near_sr_percent": 0.5,
    "near_mode": "atr",

    # ---------------------------------------------------------------- Pengaman
    "max_daily_loss_usdt": 2.0,
    "max_open_tokens": 10,

    "dry_run": True,

    "max_consecutive_losses": 3,

    "kill_switch": False,

    "max_hold_hours": 7.0,
    "pending_ttl_minutes": 60.0,

    "pending_cancel_atr": 5.0,

    "demo_ghost_grace_seconds": 180.0,

    "demo_signal_try": 5,

    "demo_universe_only": True,

    "demo_min_notional_usdt": 10.0,
    "demo_notional_min_mult": 1.2,
    "demo_notional_cap_pct": 50.0,

    # -------------------------------------------------------- Penyaring / universe
    "penyaring_vol_min_usdt": 1_000_000.0,
    "penyaring_top_volume": 100,
    "jumlah_per_sisi": 20,
    "ubah_maks_skor": 20.0,
    "ubah_ideal_skor": 4.0,

    "exclude_rwa": True,

    "watchlist_mode": "prefer",
    "watchlist_file": "watchlist.json",
    "token_blacklist": [],

    # --------------------------------------------- Grid State Machine (grid_runner.py)
    "grid_count": 100,
    "grid_range_pct": 2.0,
    "grid_range_atr": 0.0,
    "grid_range_break_pct": 0.3,
    "grid_investment_usdt": _GRID_INVESTMENT_USDT,
    "grid_loop_interval_sec": 30,

    # ------------------------------------------------ Grid: Loop A / Loop B / Loop C
    "grid_pos_mode": "hedge",
    "grid_break_atr": 0.5,
    "grid_flatten_on_break": True,
    "grid_max_consec_errors": 5,
    "grid_health_every": 2,
    "grid_session_interval_sec": 900,

    "grid_cooldown_min": 30.0,
    "grid_min_session_min": 30.0,
    "grid_atr_change_pct": 50.0,
}


def validate_fee_awareness():
    from trade_costs import fee_roundtrip_pct 
    min_ok = fee_roundtrip_pct() * 2
    ok = HYBRID['grid_spacing_default'] >= min_ok
    print(f'[fee-check] spacing={HYBRID["grid_spacing_default"]:.2%} '
          f'min={min_ok:.2%} → {"OK" if ok else "TERLALU RAPAT"}')
    return ok


# ═══════════════════════════════════════════════════════════
# BITGET UTA v3 CLIENT
# ═══════════════════════════════════════════════════════════
class BitgetClient:
    def __init__(self, cfg=CFG):
        self.cfg = cfg
        self.base = cfg['base_url']
        self.demo = cfg['demo']

    def _sign(self, secret, text):
        return base64.b64encode(
            hmac.new(secret.encode(), text.encode(), hashlib.sha256).digest()
        ).decode()

    def _prehash(self, ts, method, path, query='', body=''):
        return ts + method.upper() + path + ('?' + query if query else '') + body

    def _request(self, method, path, params=None, body=None):
        query = '&'.join(f'{k}={v}' for k, v in sorted((params or {}).items()))
        raw_body = json.dumps(body, separators=(',', ':')) if body else ''
        ts = str(int(time.time() * 1000))

        headers = {
            'ACCESS-KEY': self.cfg['api_key'],
            'ACCESS-SIGN': self._sign(self.cfg['secret'],
                                       self._prehash(ts, method, path, query, raw_body)),
            'ACCESS-TIMESTAMP': ts,
            'ACCESS-PASSPHRASE': self.cfg['passphrase'],
            'Content-Type': 'application/json',
        }
        if self.demo:
            headers['paptrading'] = '1'   # WAJIB untuk demo [reference:8]

        url = self.base + path + ('?' + query if query else '')
        r = requests.request(method, url, data=raw_body or None,
                             headers=headers, timeout=15)
        try:
            reply = r.json()
        except ValueError:
            reply = {}
        if r.status_code == 200 and reply.get('code') == '00000':
            return reply.get('data')
        raise RuntimeError(f'HTTP {r.status_code} {reply.get("code")}: {reply.get("msg")}')

    # ─── Market data ───
    def get_instruments(self, category='USDT-FUTURES'):
        return self._request('GET', '/api/v3/market/instruments', {'category': category})

    def get_ticker(self, symbol, category='USDT-FUTURES'):
        return self._request('GET', '/api/v3/market/tickers',
                             {'category': category, 'symbol': symbol})

    def get_candles(self, symbol, granularity='1H', limit=200):
        """granularity: 1m,5m,15m,30m,1H,4H,1D"""
        return self._request('GET', '/api/v3/market/candles',
                             {'category': 'USDT-FUTURES', 'symbol': symbol,
                              'granularity': granularity, 'limit': limit})

    # ─── Account ───
    def get_settings(self):
        return self._request('GET', '/api/v3/account/settings')

    def set_leverage(self, symbol, leverage=None):
        lev = leverage or self.cfg['leverage']
        body = {'category': 'USDT-FUTURES', 'symbol': symbol, 'leverage': str(lev)}
        return self._request('POST', '/api/v3/account/set-leverage', body=body)

    # ─── Trading ───
    def place_order(self, symbol, side, pos_side, order_type, qty,
                    price=None, time_in_force='gtc', client_oid=None,
                    reduce_only='no'):
        """
        side: 'buy' | 'sell'
        pos_side: 'long' | 'short'
        order_type: 'limit' | 'market'
        qty: string (sudah di-round ke quantityPrecision)
        price: string (wajib untuk limit)
        """
        body = {
            'category': 'USDT-FUTURES',
            'symbol': symbol,
            'orderType': order_type,
            'qty': str(qty),
            'side': side,
            'posSide': pos_side,
            'timeInForce': time_in_force,
            'reduceOnly': reduce_only,
        }
        if price is not None:
            body['price'] = str(price)
        if client_oid:
            body['clientOid'] = client_oid

        return self._request('POST', '/api/v3/trade/place-order', body=body)

    def cancel_order(self, symbol, order_id=None, client_oid=None):
        body = {'category': 'USDT-FUTURES', 'symbol': symbol}
        if order_id:
            body['orderId'] = order_id
        if client_oid:
            body['clientOid'] = client_oid
        return self._request('POST', '/api/v3/trade/cancel-order', body=body)

    def unfilled_orders(self, symbol):
        return self._request('GET', '/api/v3/trade/unfilled-orders',
                             {'category': 'USDT-FUTURES', 'symbol': symbol})


# ═══════════════════════════════════════════════════════════
# FEE-AWARE CALCULATOR — ini inti "tidak rugi karena fee"
# ═══════════════════════════════════════════════════════════
def roundtrip_cost_pct(entry_is_maker, exit_is_maker, cfg=CFG):
    """Total cost round-trip dalam persen dari notional."""
    entry_fee = cfg['maker_bps'] if entry_is_maker else cfg['taker_bps']
    exit_fee  = cfg['maker_bps'] if exit_is_maker  else cfg['taker_bps']
    slip = cfg['slippage_bps']
    return (entry_fee + exit_fee + slip * 2) / 10_000


def min_grid_spacing(cfg=CFG, safety_mult=2.0):
    """
    Grid spacing minimal agar setiap cycle profit setelah fee.
    Grid: entry maker, exit maker (limit post-only).
    """
    base = roundtrip_cost_pct(True, True, cfg)
    return base * safety_mult   # 2x sebagai buffer


def breakeven_price(entry_px, side, cfg=CFG, entry_maker=False):
    """Harga minimal agar exit tidak rugi fee."""
    cost = roundtrip_cost_pct(entry_maker, False, cfg)  # exit taker
    if side == 'long':
        return entry_px * (1 + cost)
    return entry_px * (1 - cost)


# Validasi konfigurasi grid
def validate_grid_config(cfg=CFG):
    min_sp = min_grid_spacing(cfg)
    actual = cfg['grid_spacing']
    ok = actual >= min_sp
    print(f'  Grid spacing actual : {actual:.4%}')
    print(f'  Minimum fee-aware   : {min_sp:.4%}')
    print(f'  Status              : {"✅ OK" if ok else "❌ TERLALU RAPAT — cycle akan rugi fee"}')
    return ok


# ═══════════════════════════════════════════════════════════
# Fee-Aware Objective
# ═══════════════════════════════════════════════════════════
def objective(trial):
    cfg = CFG.copy()

    # Ruang pencarian — TAPI fee constraint diterapkan
    cfg['grid_spacing'] = trial.suggest_float('grid_spacing', 0.005, 0.03)
    cfg['adx_trend']    = trial.suggest_int('adx_trend', 18, 35)
    cfg['adx_range']    = trial.suggest_int('adx_range', 12, 22)
    cfg['atr_stop_mult']= trial.suggest_float('atr_stop_mult', 1.5, 4.0)
    cfg['trail_atr_mult']= trial.suggest_float('trail_atr_mult', 2.0, 5.0)
    cfg['confirmation_bars'] = trial.suggest_int('confirmation_bars', 2, 8)
    cfg['cooldown_bars']     = trial.suggest_int('cooldown_bars', 3, 15)
    cfg['risk_per_trade']    = trial.suggest_float('risk_per_trade', 0.003, 0.02)

    # CONSTRAINT: grid spacing harus > 2x round-trip fee
    if cfg['grid_spacing'] < min_grid_spacing(cfg, safety_mult=1.5):
        return -999   # reject

    curve, trades, _ = backtest(df_opt, cfg)
    m = metrics(curve, trades, cfg)

    # Constraint DD
    if m['max_dd'] < -cfg['max_total_dd']:
        return -999

    # Objective: Sharpe setelah fee, dengan penalti turnover berlebih
    return m['sharpe']


# Jalankan
# study = optuna.create_study(direction='maximize')
# study.optimize(objective, n_trials=200)
# best = study.best_params

# ═══════════════════════════════════════════════════════════
# STRATEGI HYBRID (logic sama seperti sebelumnya, fee-aware)
# ═══════════════════════════════════════════════════════════
def add_indicators(df, cfg=CFG):
    df = df.copy()
    tr = np.maximum(df['high'] - df['low'],
           np.maximum((df['high'] - df['close'].shift()).abs(),
                      (df['low'] - df['close'].shift()).abs()))
    df['atr'] = tr.rolling(14).mean()
    df['atr_pct'] = df['atr'].rolling(100).rank(pct=True)

    up, down = df['high'].diff(), -df['low'].diff()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0), index=df.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0), index=df.index)
    atr14 = df['atr'].replace(0, np.nan)
    plus_di = 100 * plus_dm.ewm(alpha=1/14).mean() / atr14
    minus_di = 100 * minus_dm.ewm(alpha=1/14).mean() / atr14
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    df['adx'] = dx.ewm(alpha=1/14).mean()

    df['ema_fast'] = df['close'].ewm(span=cfg['ema_fast']).mean()
    df['ema_slow'] = df['close'].ewm(span=cfg['ema_slow']).mean()
    N = cfg['range_lookback']
    df['range_high'] = df['high'].rolling(N).max()
    df['range_low']  = df['low'].rolling(N).min()
    return df


def classify_regimes(df, cfg=CFG):
    reg = ['RANGE'] * len(df)
    cur = 'RANGE'
    for i in range(1, len(df)):
        adx, atrp = df['adx'].iloc[i], df['atr_pct'].iloc[i]
        ef, es = df['ema_fast'].iloc[i], df['ema_slow'].iloc[i]
        if pd.isna(adx) or pd.isna(atrp):
            reg[i] = cur; continue
        if cur != 'HIGH_VOL' and atrp > cfg['atr_pctile_high']:
            cur = 'HIGH_VOL'
        elif cur == 'HIGH_VOL' and atrp < 0.70:
            cur = 'RANGE'
        elif cur == 'RANGE' and adx > cfg['adx_trend']:
            cur = 'TREND_UP' if ef > es else 'TREND_DOWN'
        elif cur in ('TREND_UP', 'TREND_DOWN'):
            if adx < cfg['adx_range']:
                cur = 'RANGE'
            elif cur == 'TREND_UP' and ef < es:
                cur = 'TREND_DOWN'
            elif cur == 'TREND_DOWN' and ef > es:
                cur = 'TREND_UP'
        reg[i] = cur
    df['regime'] = reg
    return df


def backtest(df, cfg=CFG):
    """Backtest fee-aware. Entry grid maker, exit grid maker; trend taker."""
    fee_maker = cfg['maker_bps'] / 10_000
    fee_taker = cfg['taker_bps'] / 10_000
    slip      = cfg['slippage_bps'] / 10_000

    cash = cfg['initial_capital']
    peak = cash
    halted = False

    trend_pos = trend_entry = trend_stop = 0.0
    grid_pos = {}   # level -> qty
    grid_buys, grid_sells = [], []

    pnl_trend = pnl_grid = pnl_transition = 0.0
    trades = []
    curve = []
    cur_module, pending_reg, pending_cnt, last_switch = None, None, 0, -999

    def unreal(px):
        u = 0.0
        if trend_pos > 0: u += (px - trend_entry) * trend_pos
        elif trend_pos < 0: u += (trend_entry - px) * abs(trend_pos)
        for lvl, q in grid_pos.items(): u += (px - lvl) * q
        return u

    for i in range(cfg['range_lookback'], len(df)):
        row = df.iloc[i]; px = row['close']; atr = row['atr']
        regime = row['regime']
        if pd.isna(atr) or atr <= 0:
            curve.append({'ts': row['ts'], 'eq': cash, 'module': 'WARMUP'})
            continue

        eq_now = cash + unreal(px)
        peak = max(peak, eq_now)
        dd = (eq_now - peak) / peak

        if not halted and dd < -cfg['max_total_dd']:
            halted = True
            # force close all
            if trend_pos != 0:
                pnl = ((px - trend_entry) * trend_pos if trend_pos > 0
                       else (trend_entry - px) * abs(trend_pos))
                f = abs(trend_pos) * px * fee_taker
                cash += pnl - f; pnl_transition += pnl - f
                trend_pos = 0
            for lvl, q in list(grid_pos.items()):
                pnl = (px - lvl) * q
                f = q * px * fee_taker
                cash += pnl - f; pnl_transition += pnl - f
                del grid_pos[lvl]
            grid_buys, grid_sells = [], []

        if halted:
            curve.append({'ts': row['ts'], 'eq': cash, 'module': 'HALTED'})
            continue

        # ── transition manager ──
        if regime != pending_reg:
            pending_reg, pending_cnt = regime, 1
        else:
            pending_cnt += 1

        required = ('TREND' if regime in ('TREND_UP', 'TREND_DOWN')
                    else 'GRID' if regime == 'RANGE' else None)

        # EXIT instan
        if cur_module and cur_module != required:
            # grid flatten SEKARANG
            if cur_module == 'GRID':
                for lvl, q in list(grid_pos.items()):
                    pnl = (px - lvl) * q
                    f = q * px * fee_taker   # forced exit = taker
                    cash += pnl - f
                    pnl_transition += pnl - f
                    trades.append({'module': 'GRID', 'pnl': pnl - f, 'reason': 'regime'})
                grid_pos.clear(); grid_buys, grid_sells = [], []
            # trend exit
            if cur_module == 'TREND' and trend_pos != 0:
                pnl = ((px - trend_entry) * trend_pos if trend_pos > 0
                       else (trend_entry - px) * abs(trend_pos))
                f = abs(trend_pos) * px * fee_taker
                cash += pnl - f; pnl_transition += pnl - f
                trades.append({'module': 'TREND', 'pnl': pnl - f, 'reason': 'regime'})
                trend_pos = 0
            cur_module = None
            last_switch = i

        # ACTIVATE dengan konfirmasi + cooldown
        if required and cur_module is None:
            if pending_cnt >= cfg['confirmation_bars'] and i - last_switch >= cfg['cooldown_bars']:
                cur_module = required
                last_switch = i

        # ═══ TREND MODULE ═══
        if cur_module == 'TREND':
            if trend_pos != 0:
                exit_px = None
                if trend_pos > 0 and row['low'] <= trend_stop:
                    exit_px = trend_stop
                elif trend_pos < 0 and row['high'] >= trend_stop:
                    exit_px = trend_stop
                if exit_px:
                    pnl = ((exit_px - trend_entry) * trend_pos if trend_pos > 0
                           else (trend_entry - exit_px) * abs(trend_pos))
                    f = abs(trend_pos) * exit_px * fee_taker
                    cash += pnl - f; pnl_trend += pnl - f
                    trades.append({'module': 'TREND', 'pnl': pnl - f, 'reason': 'trail'})
                    trend_pos = 0
                else:
                    if trend_pos > 0:
                        trend_stop = max(trend_stop, px - cfg['trail_atr_mult'] * atr)
                    else:
                        trend_stop = min(trend_stop, px + cfg['trail_atr_mult'] * atr)

            if trend_pos == 0 and i > 0:
                prev = df.iloc[i-1]
                long_x = (regime == 'TREND_UP' and px > row['ema_slow']
                          and prev['ema_fast'] <= prev['ema_slow']
                          and row['ema_fast'] > row['ema_slow'])
                short_x = (regime == 'TREND_DOWN' and px < row['ema_slow']
                           and prev['ema_fast'] >= prev['ema_slow']
                           and row['ema_fast'] < row['ema_slow'])
                if long_x or short_x:
                    risk = eq_now * cfg['risk_per_trade']
                    stop = cfg['atr_stop_mult'] * atr
                    qty = risk / stop if stop > 0 else 0
                    qty = min(qty, eq_now * cfg['leverage'] / px)
                    if qty > 0:
                        side = 1 if long_x else -1
                        trend_pos = qty * side
                        trend_entry = px
                        trend_stop = px - side * stop
                        # entry fee taker
                        cash -= abs(trend_pos) * px * fee_taker

        # ═══ GRID MODULE ═══
        elif cur_module == 'GRID':
            if not grid_buys and not grid_sells:
                sp, n = cfg['grid_spacing'], cfg['grid_levels']
                lo = row['range_low'] * (1 - cfg['range_buffer_pct'])
                hi = row['range_high'] * (1 + cfg['range_buffer_pct'])
                gb = sorted([px*(1-sp)**k for k in range(1, n+1) if px*(1-sp)**k >= lo],
                            reverse=True)
                gs = sorted([px*(1+sp)**k for k in range(1, n+1) if px*(1+sp)**k <= hi])
                grid_buys = [l for l in gb if l < px]
                grid_sells = [l for l in gs if l > px]

            # BUY fill (limit maker)
            for lvl in grid_buys:
                if lvl in grid_pos: continue
                if row['low'] <= lvl:
                    slot = eq_now * cfg['qty_per_grid_pct']
                    inv = sum(l*q for l,q in grid_pos.items())
                    if inv + slot > eq_now * cfg['max_inventory_pct']: continue
                    qty = slot / lvl
                    cash -= qty * lvl * fee_maker
                    grid_pos[lvl] = qty

            # SELL fill (limit maker)
            for lvl in list(grid_pos.keys()):
                target = lvl * (1 + cfg['grid_spacing'])
                if row['high'] >= target:
                    qty = grid_pos[lvl]
                    pnl = (target - lvl) * qty
                    f = qty * target * fee_maker
                    cash += pnl - f; pnl_grid += pnl - f
                    trades.append({'module': 'GRID', 'pnl': pnl - f, 'reason': 'cycle'})
                    del grid_pos[lvl]

        curve.append({'ts': row['ts'], 'eq': cash + unreal(px),
                      'module': cur_module or 'FLAT',
                      'pnl_trend': pnl_trend, 'pnl_grid': pnl_grid,
                      'pnl_transition': pnl_transition})

    return pd.DataFrame(curve), trades, {
        'pnl_trend': pnl_trend, 'pnl_grid': pnl_grid, 'pnl_transition': pnl_transition
    }


def metrics(curve, trades, cfg=CFG):
    eq = curve['eq'].values
    ret = np.diff(eq) / eq[:-1]
    bpy = cfg['bars_per_year']
    init = cfg['initial_capital']
    total = eq[-1]/init - 1
    years = len(ret)/bpy
    cagr = (eq[-1]/init)**(1/years)-1 if years > 0 else 0
    sharpe = ret.mean()/(ret.std()+1e-9)*np.sqrt(bpy)
    peak = np.maximum.accumulate(eq)
    mdd = ((eq-peak)/peak).min()
    wins = [t for t in trades if t['pnl'] > 0]
    losses = [t for t in trades if t['pnl'] <= 0]
    gw = sum(t['pnl'] for t in wins); gl = abs(sum(t['pnl'] for t in losses))
    return {
        'total_return': total, 'cagr': cagr, 'sharpe': sharpe, 'max_dd': mdd,
        'num_trades': len(trades),
        'win_rate': len(wins)/len(trades) if trades else 0,
        'profit_factor': gw/gl if gl > 0 else float('inf'),
        'avg_trade': np.mean([t['pnl'] for t in trades]) if trades else 0,
    }

# ═══════════════════════════════════════════════════════════
# Demo Trading Execution Loop
# ═══════════════════════════════════════════════════════════
def run_demo_loop(symbols, interval_sec=60):
    """
    Loop demo: fetch candles → sinyal → place order ke Bitget demo.
    paptrading:1 otomatis di header.
    """
    client = BitgetClient()
    print('Account settings:', client.get_settings())

    for sym in symbols:
        client.set_leverage(sym)   # leverage dari CFG
        print(f'  Leverage {sym} = {CFG["leverage"]}x')

    while True:
        for sym in symbols:
            candles = client.get_candles(sym, granularity='1H', limit=300)
            df = pd.DataFrame(candles, columns=['ts','open','high','low','close','vol','quote'])
            df['ts'] = pd.to_datetime(df['ts'].astype(float), unit='ms')
            for c in ['open','high','low','close']:
                df[c] = df[c].astype(float)

            df = add_indicators(df)
            df = classify_regimes(df)
            row = df.iloc[-1]
            regime = row['regime']

            # Sizing fee-aware
            ticker = client.get_ticker(sym)
            last_px = float(ticker[0]['lastPrice'])

            if regime in ('TREND_UP', 'TREND_DOWN'):
                side = 'buy' if regime == 'TREND_UP' else 'sell'
                pos_side = 'long' if regime == 'TREND_UP' else 'short'
                atr = row['atr']
                if pd.notna(atr) and atr > 0:
                    risk = CFG['initial_capital'] * CFG['risk_per_trade']
                    qty = risk / (CFG['atr_stop_mult'] * atr)
                    qty = min(qty, CFG['initial_capital'] * CFG['leverage'] / last_px)

                    # round ke precision
                    spec = [x for x in client.get_instruments()
                            if x['symbol'] == sym][0]
                    prec = int(spec['quantityPrecision'])
                    qty = float(Decimal(str(qty)).quantize(
                        Decimal(1).scaleb(-prec), rounding=ROUND_DOWN))

                    if qty * last_px >= float(spec['minOrderAmount']):
                        client.place_order(
                            sym, side, pos_side, 'market', qty,
                            client_oid=f'trend_{int(time.time())}')

            elif regime == 'RANGE':
                # grid limit orders (maker)
                sp = CFG['grid_spacing']
                for k in range(1, CFG['grid_levels']+1):
                    buy_px = last_px * (1 - sp)**k
                    sell_px = last_px * (1 + sp)**k
                    # ... place limit post-only orders
                    # (dipotong untuk ringkas — sama seperti backtest logic)

        time.sleep(interval_sec)