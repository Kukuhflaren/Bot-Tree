"""
============================================================
BOT SEMI-OTOMATIS — Bitget UTA v3 USDT-M Futures
============================================================
Single file, hanya butuh .env. Tidak import file lain.

Fitur:
  - Screener otomatis (volume, spread, ATR, ADX)
  - Regime classifier (RANGE/TREND/HIGH_VOL)
  - Hybrid grid + trend, transisi asimetris
  - Fee-aware validation
  - Kill switch + manual override
  - State persistence, crash-safe
  - CLI: --scan, --once, --loop, --pause, --close-all, --status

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
    for _line in _ENV.read_text().splitlines():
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
    'base_url': 'https://api.bitget.com',
    'api_key': _env('BITGET_DEMO_KEY', 'BITGET_API_KEY', default=''),
    'secret': _env('BITGET_DEMO_SECRET', 'BITGET_SECRET_KEY', 'BITGET_API_SECRET', default=''),
    'passphrase': _env('BITGET_DEMO_PASS', 'BITGET_PASSPHRASE', default=''),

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

    # ─── Grid ───
    'grid_levels': int(_env('GRID_LEVELS', default='5')),
    'grid_spacing': float(_env('GRID_SPACING', default='0.012')),
    'qty_per_grid_pct': float(_env('GRID_QTY_PCT', default='0.04')),
    'max_inventory_pct': float(_env('GRID_MAX_INV', default='0.40')),
    'range_lookback': int(_env('RANGE_LOOKBACK', default='200')),
    'range_buffer_pct': float(_env('RANGE_BUFFER', default='0.03')),

    # ─── Kill switch ───
    'max_total_dd': float(_env('MAX_DD', default='0.20')),

    # ─── Market data ───
    'granularity': _env('GRANULARITY', default='15m'),
    'candle_limit': int(_env('CANDLE_LIMIT', default='300')),

    # ─── Loop ───
    'poll_interval_sec': int(_env('POLL_INTERVAL', default='60')),
    'rescan_after_bars': int(_env('RESCAN_AFTER_BARS', default='8')),  # re-screen tiap 8 bar (~2 jam di 15m)
}

STATE_FILE = Path('bot_state.json')
JOURNAL_FILE = Path('bot_journal.jsonl')

# ═══════════════════════════════════════════════════════════════
# BITGET UTA v3 CLIENT
# ═══════════════════════════════════════════════════════════════
class BitgetClient:
    def __init__(self, cfg):
        self.cfg = cfg
        self.demo = cfg['mode'] == 'demo'
        self.session = requests.Session()

    def _sign(self, ts, method, path, query='', body=''):
        msg = ts + method.upper() + path + ('?' + query if query else '') + body
        mac = hmac.new(self.cfg['secret'].encode(), msg.encode(), hashlib.sha256)
        return base64.b64encode(mac.digest()).decode()

    def _request(self, method, path, params=None, body=None):
        ts = str(int(time.time() * 1000))
        query = '&'.join(f'{k}={v}' for k, v in (params or {}).items())
        body_str = json.dumps(body, separators=(',', ':')) if body else ''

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

        url = self.cfg['base_url'] + path + ('?' + query if query else '')
        try:
            if method.upper() == 'GET':
                r = self.session.get(url, headers=headers, timeout=15)
            elif method.upper() == 'POST':
                r = self.session.post(url, headers=headers, data=body_str, timeout=15)
            else:
                raise ValueError(f'Method {method} tidak didukung')
        except requests.RequestException as e:
            raise RuntimeError(f'Network error: {e}')

        try:
            data = r.json()
        except ValueError:
            raise RuntimeError(f'HTTP {r.status_code}: {r.text[:200]}')

        if r.status_code != 200:
            raise RuntimeError(f'HTTP {r.status_code}: {data.get("msg", r.text[:150])}')
        if data.get('code') != '00000':
            raise RuntimeError(f'API {data.get("code")}: {data.get("msg", "unknown")}')
        return data.get('data')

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
        try:
            d = self._request('GET', '/api/v3/account/accounts',
                              {'category': 'USDT-FUTURES'})
        except RuntimeError:
            return {}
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
        try:
            return self._request('GET', '/api/v3/position/current-position', params) or []
        except RuntimeError:
            return []

    def get_open_orders(self, symbol=None):
        params = {'category': 'USDT-FUTURES'}
        if symbol:
            params['symbol'] = symbol
        try:
            return self._request('GET', '/api/v3/trade/unfilled-orders', params) or []
        except RuntimeError:
            return []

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
        return self._request('POST', '/api/v3/trade/place-order', body=body)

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
    """
    Nilai 1 simbol. Return dict: {eligible, score, reason, ...}
    strategy: 'grid' | 'trend' | 'auto'
    """
    r = {'symbol': symbol, 'eligible': False, 'score': 0, 'reason': ''}

    inst = inst_cache.get(symbol)
    if not inst:
        r['reason'] = 'no instrument'
        return r

    status = inst.get('status')
    if status and status not in ('normal', 'listed'):
        r['reason'] = f'status={status}'
        return r

    # Min notional
    try:
        min_notional = float(inst.get('minTradeUSDT') or 5)
    except (TypeError, ValueError):
        min_notional = 5.0
    slot = cfg['capital_usdt'] * cfg['qty_per_grid_pct']
    if min_notional > slot * 0.9:
        r['reason'] = f'minNotional {min_notional} > slot {slot:.1f}'
        return r

    # Ticker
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

    # Candles
    try:
        raw = client.get_candles(symbol, limit=100)
    except Exception as e:
        r['reason'] = f'candles: {e}'
        return r
    if not raw or len(raw) < 60:
        r['reason'] = f'candles {len(raw)}'
        return r

    df = pd.DataFrame(raw, columns=['ts', 'open', 'high', 'low', 'close',
                                      'bv', 'qv'])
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

    # Score
    score = 0
    score += min(vol24 / 100_000_000, 3) * 10          # max 30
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
    return r


def scan_universe(client, cfg, strategy='auto', max_symbols=1, inst_cache=None):
    """Scan semua USDT-Futures, return list simbol terpilih + detail."""
    print(f"\n[SCAN] strategy={strategy}, max={max_symbols}")
    if inst_cache is None:
        try:
            insts = client.get_instruments()
        except Exception as e:
            print(f"  ❌ instruments: {e}")
            return []
        inst_cache = {i.get('symbol'): i for i in insts if i.get('symbol')}

    blacklist = {s.strip() for s in cfg['screener_blacklist'] if s.strip()}

    candidates = [s for s in inst_cache
                  if s.endswith('USDT') and s not in blacklist]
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
    Return (tm_baru, action, module)
    """
    required = _required_module(regime)

    if regime != tm.get('pending_regime'):
        tm['pending_regime'] = regime
        tm['pending_count'] = 1
    else:
        tm['pending_count'] = tm.get('pending_count', 0) + 1

    active = tm.get('active', 'FLAT')

    # EXIT instan
    if active != 'FLAT' and active != required:
        tm['active'] = 'FLAT'
        tm['last_switch_bar'] = bar_idx
        return tm, 'DEACTIVATE', active

    # ENTER dengan konfirmasi
    if active == 'FLAT' and required != 'FLAT':
        if tm['pending_count'] < cfg['confirmation_bars']:
            return tm, 'HOLD', None
        if bar_idx - tm.get('last_switch_bar', -999) < cfg['cooldown_bars']:
            return tm, 'HOLD', None
        tm['active'] = required
        tm['last_switch_bar'] = bar_idx
        return tm, 'ACTIVATE', required

    return tm, 'HOLD', None


# ═══════════════════════════════════════════════════════════════
# GRID PLAN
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
    """Ambil instruments sekali per siklus dan simpan di dict cache."""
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
            st = json.loads(STATE_FILE.read_text())
            if isinstance(st, dict):
                st['_needs_exchange_sync'] = True
                return st
        except Exception:
            pass
    return {'_needs_exchange_sync': True}


def save_state(state):
    to_save = {k: v for k, v in state.items() if not str(k).startswith('_')}
    STATE_FILE.write_text(json.dumps(to_save, indent=2, default=str))


def log_journal(event):
    line = json.dumps({'ts': datetime.now().isoformat(), **event}, default=str)
    with JOURNAL_FILE.open('a') as f:
        f.write(line + '\n')
    print(f"  📓 {event.get('event')} {event.get('symbol', '')}")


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
    """
    Sinkronkan posisi terbuka dan order aktif dari exchange saat start/restart.
    Exchange menjadi sumber kebenaran untuk posisi & order terbuka.
    """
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

    # Pastikan simbol dengan posisi/order terbuka di exchange ikut dipantau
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

        # Pisahkan order open buy grid vs reduce-only TP sell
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

        # Rekonsiliasi GRID vs TREND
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

            # Jika ada posisi long terbuka & ada TP sell aktif, tandai level terkait sebagai filled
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
                # Posisi long ada di exchange tetapi order TP hilang setelah restart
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
            # Tidak ada posisi maupun order aktif di exchange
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
# ORDER EXECUTION
# ═══════════════════════════════════════════════════════════════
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
            print(f"    ❌ {e}")
            return None

    if action == 'close_trend':
        side = payload['side']
        print(f"    → CLOSE {side}")
        if dry_run:
            return {'dry_run': True}
        try:
            return client.close_position(symbol, side)
        except Exception as e:
            print(f"    ❌ {e}")
            return None

    if action == 'cancel_all':
        print("    → CANCEL ALL")
        if dry_run:
            return True
        try:
            client.cancel_all(symbol)
            return True
        except Exception as e:
            print(f"    ❌ {e}")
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
            print(f"    ❌ {e}")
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
            print(f"    ❌ {e}")
            return None

    return None


# ═══════════════════════════════════════════════════════════════
# GRID LIFECYCLE
# ═══════════════════════════════════════════════════════════════
def grid_place_initial(client, symbol, state, cfg, inst, dry_run):
    grid = state.get('grid') or {}
    equity = state.get('equity', cfg['capital_usdt'])
    slot = equity * cfg['qty_per_grid_pct']

    for lvl in grid.get('buy_levels', []):
        if lvl.get('order_id'):
            continue
        px = lvl['price']
        qty = slot / px
        r = exec_action(client, symbol, 'grid_buy',
                         {'price': px, 'qty': qty}, inst, dry_run)
        if r is not None:
            lvl['order_id'] = r.get('orderId') if isinstance(r, dict) else None
            lvl['qty'] = qty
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
    open_ids = {o.get('orderId') for o in opens if o.get('orderId')}
    sp = cfg['grid_spacing']

    for lvl in grid.get('buy_levels', []):
        oid = lvl.get('order_id')
        if not oid or lvl.get('filled'):
            continue
        if oid not in open_ids:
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

    remaining = []
    for tp in grid.get('tp_levels', []):
        oid = tp.get('order_id')
        if oid and oid in open_ids:
            remaining.append(tp)
            continue
        if oid is None and not dry_run:
            # Order TP belum sempat terpasang sebelum restart -> pasang sekarang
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

    # Pause?
    if state.get('paused'):
        print("  ⏸  PAUSED — skip")
        return state

    # Cache instruments sekali per siklus
    cycle_cache = {}
    try:
        inst_cache = get_instruments_cached(client, cycle_cache)
    except Exception as e:
        print(f"  ⚠ gagal cache instruments: {e}")
        inst_cache = {}

    # Sinkronisasi posisi & order aktif dari exchange saat start/restart
    if state.get('_needs_exchange_sync'):
        try:
            state = sync_from_exchange(client, state, cfg, inst_cache)
        except Exception as e:
            print(f"  ⚠ sync exchange gagal: {e}")

    # Rescan?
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
            save_state(state)
            return state

    symbols = state.get('symbols', [])

    # Equity total
    try:
        bal = client.get_balance()
    except Exception:
        bal = {}
    total_eq = bal.get('USDT', cfg['capital_usdt'])
    per_sym = total_eq / max(len(symbols), 1)
    print(f"  Equity total: {total_eq:.2f}, per simbol: {per_sym:.2f}")

    # Kill switch portfolio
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
        log_journal({'event': 'killswitch', 'dd': dd})
        save_state(state)
        return state

    if state.get('halted'):
        print("  ⏸  HALTED — jalankan --resume untuk clear")
        save_state(state)
        return state

    # Iterasi per simbol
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
    save_state(state)
    return state


def _trade_symbol(client, symbol, sym_state, cfg, dry_run, inst_cache=None):
    """Trade 1 simbol: fetch → regime → transition → action."""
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

    df = pd.DataFrame(raw, columns=['ts', 'open', 'high', 'low', 'close', 'bv', 'qv'])
    for c in ['open', 'high', 'low', 'close']:
        df[c] = df[c].astype(float)
    df['ts'] = pd.to_datetime(df['ts'].astype('int64'), unit='ms')

    last_ts = sym_state.get('last_ts')
    cur_ts = str(df['ts'].iloc[-1])
    if last_ts == cur_ts:
        print(f"    ⏭ bar {cur_ts} sudah diproses")
        # Tetap sync grid
        if sym_state.get('tm', {}).get('active') == 'GRID':
            sym_state = grid_sync_fills(client, symbol, sym_state, cfg, inst, dry_run)
        return sym_state

    df = enrich_indicators(df, cfg)
    df = classify_regimes(df, cfg)
    latest = df.iloc[-1]
    regime = latest['regime']
    bar_idx = len(df) - 1
    equity = sym_state.get('equity', cfg['capital_usdt'])

    print(f"    close={latest['close']:.2f} regime={regime} "
          f"adx={latest['adx']:.1f} atr%={latest['atr_pct']:.2f} eq={equity:.2f}")

    # Transition
    tm = sym_state.get('tm') or {'active': 'FLAT', 'pending_regime': None,
                                   'pending_count': 0, 'last_switch_bar': -999}
    tm, action, module = update_transition(tm, bar_idx, regime, cfg)
    sym_state['tm'] = tm
    print(f"    transition: {action} {module or ''}")

    # ─── DEACTIVATE ───
    if action == 'DEACTIVATE':
        print(f"    ⛔ DEACTIVATE {module}")
        exec_action(client, symbol, 'cancel_all', {}, inst, dry_run)
        for side in ('long', 'short'):
            exec_action(client, symbol, 'close_trend', {'side': side}, inst, dry_run)
        sym_state['trend'] = None
        sym_state['grid'] = None
        log_journal({'event': 'deactivate', 'symbol': symbol,
                      'from': module, 'regime': regime})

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
                        log_journal({'event': 'trend_open', 'symbol': symbol,
                                      'side': side, 'entry': float(row['close']),
                                      'qty': qty, 'stop': stop})
            else:
                print("    ⚠ tidak ada cross EMA bar ini")

        elif module == 'GRID':
            buys, sells = build_grid_levels(
                float(latest['close']),
                float(latest['range_low']),
                float(latest['range_high']), cfg,
            )
            sym_state['grid'] = {
                'buy_levels': [{'price': p, 'order_id': None, 'filled': False, 'qty': 0}
                                for p in buys],
                'sell_levels': [{'price': p} for p in sells],
                'tp_levels': [],
            }
            print(f"    ✅ GRID {len(buys)} buy, {len(sells)} sell")
            sym_state = grid_place_initial(client, symbol, sym_state, cfg, inst, dry_run)
            log_journal({'event': 'grid_activate', 'symbol': symbol,
                          'levels': len(buys)})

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
                print(f"    📈 trailing stop → {new_stop:.2f}")

    # ─── Grid sync ───
    if tm.get('active') == 'GRID' and sym_state.get('grid'):
        sym_state = grid_sync_fills(client, symbol, sym_state, cfg, inst, dry_run)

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

    # Fee-aware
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

    # Kredensial
    if not (CFG['api_key'] and CFG['secret'] and CFG['passphrase']):
        print("❌ Kredensial tidak lengkap di .env")
        print("   Butuh: BITGET_DEMO_KEY/SECRET/PASS atau BITGET_API_KEY/...")
        sys.exit(1)

    client = BitgetClient(CFG)

    # Command dispatch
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