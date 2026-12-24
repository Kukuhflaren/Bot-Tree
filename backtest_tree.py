"""
============================================================
BACKTEST-TREE v5.3 — backtest MULTI-ASET LONG/SHORT untuk Bot-Tree.py (versi berfitur)
============================================================
Memakai fungsi strategi yang SAMA dengan bot (signal_at, plan_basket,
tp_price_for, regime_lookup, aturan pengaman) sehingga hasil sebanding dengan live.

Arah per aset ditentukan REZIM timeframe tinggi (REGIME_TF, EMA50/EMA200 + ADX):
bullish kuat → LONG, bearish kuat → SHORT, selain itu tidak trade. Candle HTF dibuat dengan
meresample candle TF-entry (tidak perlu unduhan terpisah), dan hanya bar HTF yang SUDAH TUTUP
yang dipakai pada setiap bar entry (tanpa look-ahead). Karena itu data harus cukup panjang untuk
pemanasan EMA200 HTF: 15m ≈ 2,5 hari, 30m ≈ 5 hari, 1h ≈ 10 hari, 4h ≈ 40 hari (+ buffer).

Asumsi simulasi (konservatif):
  • Sinyal dari candle tutup bar i → order aktif mulai bar i+1.
  • TP = limit maker; SL = taker + slippage.
  • Entry level-1 mengikuti ENTRY_MODE (--set entry_mode=...):
      limit_far  : limit jauh (lama) — maker, fill bila harga naik ke level
      limit_near : limit tipis di atas ask — maker, fill bila harga menyentuh level
      market     : market di open bar berikutnya (taker + slippage); batal bila
                   open sudah < level-1 × (1 − ENTRY_MAX_SLIP_BPS)
      hybrid     : limit tipis dulu. Bila harga menyentuh level, hanya BT_MAKER_FILL_PROB
                   yang dianggap terisi maker dalam jendela chase (sisanya, dan semua yang
                   tidak tersentuh, jatuh ke market di open bar dengan syarat slippage yang sama).
                   BT_MAKER_FILL_PROB adalah ASUMSI — ukur dari log demo lalu isi nilainya.
      Level 2..N selalu limit maker. Fee taker level-1 ikut menggeser TP minimum.
  • Simetri long/short: short terisi bila high ≥ level, long terisi bila low ≤ level; SL/likuidasi/TP
    dicerminkan (long: SL di bawah, TP di atas rata-rata). Entry market long membeli di open×(1+slip).
  • Bila dalam satu bar level terisi, TP baru aktif bar berikutnya.
  • Bila SL dan TP tersentuh di bar yang sama → dianggap SL dulu.
  • TP hanya terisi bila harga MENEMBUS level (low < tp), bukan sekadar menyentuh.
  • Funding rate historis DIBEBANKAN pada tiap jam settlement (bila datanya terunduh).
  • Fitur bot yang disimulasikan: entry_filter, soft_exit, funding_max, symbol_perf, regime_sizing,
    be_profit_atr. SL break-even diputuskan dari harga TUTUP bar (live: tiap 20 detik) dan aktif
    mulai bar berikutnya. TIDAK bisa disimulasikan dari candle: partial fill, rekonsiliasi, spread,
    sinyal basi, dan pemicu likuidasi nyata per simbol.
  Satu portofolio: equity, slot, batas harian & kill-switch dibagi semua aset.

Contoh:
  python backtest_tree.py --download --symbols auto:15 --days 60
  python backtest_tree.py --symbols BTCUSDT,ETHUSDT,SOLUSDT --days 60
  python backtest_tree.py --data-dir data --folds 4
  python backtest_tree.py --optimize 60
  python backtest_tree.py --synthetic 6        # uji alat saja, BUKAN bukti profit
  python backtest_tree.py --set grid_orders=4 --set tp_atr_mult=1.0
  python backtest_tree.py --compare-strategy   # martingale vs fixed vs single (vs custom)
  python backtest_tree.py --compare-features   # tiap fitur baru diuji sendiri vs dasar
  python backtest_tree.py --set entry_filter=strict --set soft_exit=be_then_close
  python backtest_tree.py --compare-entry      # bandingkan mode entry pada data & sinyal yang sama
  python backtest_tree.py --set regime_tf=30m  # satu rezim HTF tertentu
  python backtest_tree.py --compare-regime     # bandingkan rezim 15m,30m,1h (data, periode & parameter identik)
  python backtest_tree.py --compare-regime 15m,30m,1h,4h --set min_atr_pct=0.0016
"""
import argparse
import copy
import csv
import importlib.util
import json
import math
import random
import statistics
import sys
import time
from bisect import bisect_right
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('bot_tree', HERE / 'Bot-Tree.py')
bt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bt)
if not hasattr(bt, 'sized_plan'):
    sys.exit('Bot-Tree.py di folder ini masih versi lama — ganti dengan versi baru.')
bt.log_journal = lambda event: None          # backtest TIDAK boleh menulis ke journal bot live
_bot_print = lambda *a, **k: None
bt.print = _bot_print                        # pesan dari fungsi bot (mis. blokir simbol) dibungkam

# nilai 'semua fitur mati', dipakai sebagai dasar --compare-features
FEATURES_OFF = {'entry_filter': 'normal', 'soft_exit': 'off', 'soft_exit_on_neutral': False, 'funding_max': 0.0,
                'symbol_perf': False, 'regime_sizing': False, 'be_profit_atr': 0.0}
MANUAL_EXITS = ('kill', 'daily', 'akhir_data')

BASE = 'https://api.bitget.com'


# ═══════════════════════════════════════════════════════════════
# DATA
# ═══════════════════════════════════════════════════════════════
def csv_path(data_dir, symbol, gran):
    return Path(data_dir) / f'{symbol}_{gran}.csv'


def save_csv(path, candles):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['t', 'o', 'h', 'l', 'c', 'v', 'q'])
        for c in candles:
            w.writerow([c['t'], c['o'], c['h'], c['l'], c['c'], c['v'], c['q']])


def load_csv(path):
    out = []
    with Path(path).open() as f:
        for r in csv.DictReader(f):
            out.append({k: (int(float(r[k])) if k == 't' else float(r[k])) for k in ('t', 'o', 'h', 'l', 'c', 'v', 'q')})
    out.sort(key=lambda x: x['t'])
    return out


def public_get(path, params):
    for attempt in range(4):
        try:
            r = requests.get(BASE + path, params=params, timeout=15)
            j = r.json()
            if str(j.get('code')) == '00000':
                return j.get('data')
        except Exception:
            pass
        time.sleep(0.5 * (attempt + 1))
    return None


def download_symbol(symbol, days, gran):
    """Unduh candle lewat endpoint publik history-candles (maks 100/permintaan)."""
    bar_ms = bt.granularity_to_seconds(gran) * 1000
    end = int(time.time() * 1000)
    start = end - days * 86_400_000
    got = {}
    cursor = end
    while cursor > start:
        win_start = cursor - 100 * bar_ms
        data = public_get('/api/v3/market/history-candles', {
            'category': 'USDT-FUTURES', 'symbol': symbol, 'interval': bt.to_interval(gran),
            'type': 'market', 'startTime': str(win_start), 'endTime': str(cursor), 'limit': '100'})
        rows = bt.parse_candles(bt._as_list(data))
        rows = [r for r in rows if r['t'] < cursor]
        if not rows:
            break
        for r in rows:
            got[r['t']] = r
        new_cursor = min(r['t'] for r in rows)
        if new_cursor >= cursor:
            break
        cursor = new_cursor
        time.sleep(0.06)
    candles = sorted(got.values(), key=lambda x: x['t'])
    return [c for c in candles if c['t'] >= start]


def load_instruments(data_dir, refresh):
    """Spesifikasi kontrak (presisi, min order, penanda RWA), disimpan agar uji ulang identik."""
    p = Path(data_dir) / 'instruments.json'
    if p.exists() and not refresh:
        return json.loads(p.read_text(encoding='utf-8'))
    rows = bt._as_list(public_get('/api/v3/market/instruments', {'category': 'USDT-FUTURES'}))
    out = {r['symbol']: r for r in rows if r.get('symbol')}
    if out:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out), encoding='utf-8')
    elif p.exists():
        return json.loads(p.read_text(encoding='utf-8'))
    return out


def download_funding(symbol, days):
    """[(ts_ms, rate)] urut naik. Halaman diambil sampai cukup jauh atau tidak ada data baru."""
    start = int(time.time() * 1000) - days * 86_400_000
    got = {}
    for page in range(1, 60):
        data = public_get('/api/v3/market/history-fund-rate', {
            'category': 'USDT-FUTURES', 'symbol': symbol, 'limit': '100', 'cursor': str(page)})
        rows = (data or {}).get('resultList') or [] if isinstance(data, dict) else []
        new = {int(r['fundingRateTimestamp']): bt._f(r.get('fundingRate'))
               for r in rows if r.get('fundingRateTimestamp')}
        if not set(new) - set(got):
            break
        got.update(new)
        if min(got) <= start:
            break
        time.sleep(0.06)
    return sorted(got.items())


def funding_data(data_dir, symbols, days, refresh):
    out, short = {}, []
    for s in symbols:
        p = Path(data_dir) / f'{s}_funding.csv'
        if refresh or not p.exists():
            rows = download_funding(s, days)
            if rows:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(''.join(f'{t},{r}\n' for t, r in rows))
        if p.exists():
            out[s] = [(int(t), float(r)) for t, r in (x.split(',') for x in p.read_text().split())]
        if not out.get(s) or out[s][0][0] > time.time() * 1000 - days * 0.9 * 86_400_000:
            short.append(s)
    if short:
        print(f"  ⚠ riwayat funding tidak lengkap untuk {len(short)} aset — bagian kosong dianggap 0")
    return out


def top_symbols(n, cfg, inst):
    """Penyaringan sama dengan screener bot: stablecoin, watchlist, blacklist, RWA, volume, spread."""
    data = public_get('/api/v3/market/tickers', {'category': 'USDT-FUTURES'})
    rows = []
    for t in bt._as_list(data):
        s = t.get('symbol', '')
        base = s[:-4].upper()
        if not s.endswith('USDT') or base in bt.STABLECOIN or base in cfg['blacklist']:
            continue
        if cfg['watchlist'] and base not in cfg['watchlist']:
            continue
        if cfg['exclude_rwa'] and base not in cfg['watchlist'] and bt.is_rwa_inst(inst.get(s, {})):
            continue
        bid, ask, last = (bt._f(t.get(k)) for k in ('bid1Price', 'ask1Price', 'lastPrice'))
        if min(bid, ask, last) <= 0 or (ask - bid) / last * 1e4 > cfg['max_spread_bps']:
            continue
        if bt._f(t.get('turnover24h')) >= cfg['min_vol24_usdt']:
            rows.append((bt._f(t.get('turnover24h')), s))
    rows.sort(reverse=True)
    return [s for _, s in rows[:n]]


def synthetic_data(n_symbols, bars, gran, seed=7):
    """Data acak berpindah-rezim (naik/turun/sideways + lonjakan). HANYA untuk menguji alat."""
    rnd = random.Random(seed)
    bar_ms = bt.granularity_to_seconds(gran) * 1000
    t0 = int(time.time() * 1000) - bars * bar_ms
    market = []
    drift, left = 0.0, 0
    for _ in range(bars):
        if left <= 0:
            drift = rnd.choice([-0.0004, -0.0001, 0.0, 0.0, 0.0001, 0.0004])
            left = rnd.randint(150, 900)
        left -= 1
        market.append(drift + rnd.gauss(0, 0.0012))
    out = {}
    for k in range(n_symbols):
        p, cs = 100.0 * (k + 1), []
        beta, vol = rnd.uniform(0.6, 1.4), rnd.uniform(0.0008, 0.002)
        for i in range(bars):
            o = p
            r = beta * market[i] + rnd.gauss(0, vol)
            if rnd.random() < 0.0015:
                r += rnd.choice([-1, 1]) * rnd.uniform(0.01, 0.03)
            p = max(o * (1 + r), 0.01)
            hi = max(o, p) * (1 + abs(rnd.gauss(0, vol / 2)))
            lo = min(o, p) * (1 - abs(rnd.gauss(0, vol / 2)))
            cs.append({'t': t0 + i * bar_ms, 'o': o, 'h': hi, 'l': lo, 'c': p,
                       'v': 1000.0, 'q': 1000.0 * p * 50})
        out[f'SYN{k + 1}USDT'] = cs
    return out


# ═══════════════════════════════════════════════════════════════
# MESIN SIMULASI
# ═══════════════════════════════════════════════════════════════
def effective_regime_tf(cfg):
    """Sama dengan bot: bila REGIME_TF tidak lebih besar dari TF-entry, pakai 1h."""
    gran = cfg['regime_tf']
    if bt.granularity_to_seconds(gran) <= bt.granularity_to_seconds(cfg['granularity']):
        return '1h'
    return gran


def resample(candles, src_sec, dst_sec):
    """Gabungkan candle TF-entry menjadi candle HTF (bucket sejajar epoch UTC, seperti exchange).
    Bucket yang tidak lengkap dibuang supaya tidak ada candle HTF palsu."""
    ratio = dst_sec // src_sec
    ms = dst_sec * 1000
    buckets = {}
    for c in candles:
        buckets.setdefault(c['t'] // ms, []).append(c)
    out = []
    for k in sorted(buckets):
        g = buckets[k]
        if len(g) != ratio:
            continue
        out.append({'t': k * ms, 'o': g[0]['o'], 'h': max(x['h'] for x in g), 'l': min(x['l'] for x in g),
                    'c': g[-1]['c'], 'v': sum(x['v'] for x in g), 'q': sum(x['q'] for x in g)})
    return out


class Market:
    """Fitur, rezim HTF & sinyal per aset, dihitung sekali (kausal) lalu di-cache."""

    def __init__(self, data, cfg, inst=None, funding=None):
        self.cfg = cfg
        self.inst, self.funding, self.reg_adx = inst or {}, funding or {}, {}
        self.syms = sorted(data)
        self.F, self.idx, self.vol24, self.sig_cache, self.reg = {}, {}, {}, {}, {}
        bar_s = bt.granularity_to_seconds(cfg['granularity'])
        bars_day = max(1, int(86400 / bar_s))
        self.htf = effective_regime_tf(cfg)
        hs = bt.granularity_to_seconds(self.htf)
        if hs % bar_s:
            sys.exit(f"regime_tf={self.htf} tidak kelipatan granularity={cfg['granularity']} — tidak bisa diresample")
        for s in self.syms:
            cs = data[s]
            self.F[s] = bt.compute_features(cs, cfg)
            self.idx[s] = {c['t']: i for i, c in enumerate(cs)}
            q = [c['q'] if c['q'] > 0 else c['v'] * c['c'] for c in cs]
            acc, run = [], 0.0
            for i, x in enumerate(q):
                run += x
                if i >= bars_day:
                    run -= q[i - bars_day]
                acc.append(run)
            self.vol24[s] = acc
            # rezim HTF per bar TF-entry (hanya bar HTF yang sudah tutup pada penutupan bar itu)
            hc = resample(cs, bar_s, hs)
            if len(hc) > bt.regime_warmup(cfg) + 10:
                Fh = bt.compute_features(hc, bt.regime_cfg(cfg))
                look = bt.regime_lookup(Fh, cfg, hs)
                self.reg[s] = [look(c['t'] + bar_s * 1000) for c in cs]
                closes = [c['t'] + hs * 1000 for c in hc]
                pos = [bisect_right(closes, c['t'] + bar_s * 1000) - 1 for c in cs]
                self.reg_adx[s] = [Fh['adx'][j] if j >= 0 else 0.0 for j in pos]
            else:
                self.reg_adx[s] = [0.0] * len(cs)
                self.reg[s] = [None] * len(cs)
        self.times = sorted({t for s in self.syms for t in self.idx[s]})
        # simulasi baru dimulai setelah pemanasan EMA TF-entry & rezim HTF (sebelum itu pasti tidak ada trade)
        warm_s = max(bt.regime_warmup(cfg) * hs, bt.warmup_bars(cfg) * bar_s)
        self.t_start = min(self.times) + int(warm_s * 1000) if self.times else None

    def sig(self, s, i, cfg, side=None):
        """side=None: arah dari rezim HTF (kandidat entry). side=arah basket: untuk basket berjalan
        (sama dengan fetch_signal di bot; rezim tetap dilaporkan di sig['regime_dir'])."""
        reg = self.reg[s][i]
        use = side or reg
        key = (s, i, use)
        v = self.sig_cache.get(key)
        if v is None:
            v = bt.signal_at(self.F[s], i, cfg, use)
            v['regime_dir'] = reg
            self.sig_cache[key] = v
        return v


def run_backtest(mkt, cfg, equity0=100.0, t_from=None, t_to=None):
    bar_s = bt.granularity_to_seconds(cfg['granularity'])
    maker, taker = cfg['maker_bps'] / 1e4, cfg['taker_bps'] / 1e4
    slip = cfg['slippage_bps'] / 1e4
    lev = cfg['leverage']
    liq_pct = max(1.0 / lev - 0.005, 0.002)
    if t_from is None:
        t_from = mkt.t_start
               # lewati masa pemanasan indikator & rezim (kurva equity/walk-forward tidak diisi bar kosong)

    cash = equity0
    peak = equity0
    baskets, cool, trades, curve = {}, {}, [], []
    consec, blocked_until = 0, -1
    state = {}                              # performa per simbol (sama dengan state bot)
    mkt.sig_cache.clear()                   # filter entry bisa berbeda antar percobaan
    fund_i = {}
    day_key, day_start, day_blocked = None, equity0, False
    halted = False
    max_dd_seen = 0.0

    def mtm(t):
        eq = cash
        for s, b in baskets.items():
            i = mkt.idx[s].get(t)
            if b['qty'] > 0 and i is not None:
                eq += bt.sgn_of(b['side']) * (b['cost'] / b['qty'] - mkt.F[s]['c'][i]) * b['qty']
        return eq

    def close_basket(s, b, i, t, px, kind, taker_exit):
        nonlocal cash, consec, blocked_until
        pnl = bt.sgn_of(b['side']) * (b['cost'] / b['qty'] - px) * b['qty']
        fee = px * b['qty'] * (taker if taker_exit else maker)
        cash += pnl - fee
        net = pnl - fee - b['fees'] - b['funding']
        trades.append({'symbol': s, 'side': b['side'], 'open_t': b['open_t'], 'close_t': t,
                       'levels': b['filled'], 'avg': b['cost'] / b['qty'], 'exit': px, 'reason': kind,
                       'net': net, 'bars': i - b['open_i'], 'taker_entry': b['taker_qty'] > 0,
                       'fees': fee + b['fees'], 'funding': b['funding']})
        if kind not in MANUAL_EXITS:
            bt.record_perf(state, cfg, s, net, now=t / 1000)
        if kind in ('tp', 'be_stop') or (kind == 'soft_exit' and net > 0):
            consec = 0
            cool[s] = i + cfg['tp_cooldown_bars']
        elif kind in MANUAL_EXITS:
            cool[s] = i + cfg['tp_cooldown_bars']
        else:
            consec += 1
            cool[s] = i + cfg['sl_cooldown_bars']
            if consec >= cfg['max_consec_sl']:
                blocked_until = i + cfg['consec_sl_pause_bars']
                consec = 0
        del baskets[s]

    for t in mkt.times:
        if (t_from and t < t_from) or (t_to and t >= t_to):
            continue
        if halted:
            break
        # ── 1. simulasi bar ini untuk basket yang ada ──
        for s in list(baskets):
            i = mkt.idx[s].get(t)
            if i is None:
                continue
            b, F = baskets[s], mkt.F[s]
            side = b['side']
            sgn = bt.sgn_of(side)
                   # +1 short, -1 long
            h, lo = F['h'][i], F['l'][i]
            adv, fav = (h, lo) if sgn > 0 else (lo, h)
                   # adv = ekstrem bar yang MELAWAN posisi (short: high, long: low); fav = yang menguntungkan
            if i <= b['created_i']:
                continue
            if b['qty'] > 0 and s in mkt.funding:       # settlement funding yang jatuh pada bar ini
                rows = mkt.funding[s]
                k = fund_i.get(s)
                if k is None:
                    k = bisect_right(rows, (t - 1, float('inf')))
                while k < len(rows) and rows[k][0] < t:
                    k += 1
                while k < len(rows) and rows[k][0] < t + bar_s * 1000:
                    cost = -sgn * rows[k][1] * b['qty'] * F['o'][i]     # rate positif: long membayar
                    cash -= cost
                    b['funding'] += cost
                    k += 1
                fund_i[s] = k
            newfill = False
            if not b['l0_done']:
                b['l0_done'] = True
                l0, mode = b['levels'][0], cfg['entry_mode']
                if mode in ('market', 'hybrid') and l0['state'] == 'pending':
                    maker_ok = False
                    if mode == 'hybrid' and sgn * (adv - l0['price']) >= 0:
                        rnd = random.Random(f"{s}|{b['created_i']}")
                        maker_ok = rnd.random() < cfg['bt_maker_fill_prob']
                    if not maker_ok:
                        px_ref = F['o'][i]
                        sb = cfg['entry_max_slip_bps'] / 1e4
                        if sgn * (px_ref - l0['price'] * (1 - sgn * sb)) >= 0:
                                   # short: open tidak lebih rendah dari L1−slip | long: open tidak lebih tinggi dari L1+slip
                            fill_px = px_ref * (1 - sgn * slip)
                            l0['state'] = 'filled'
                            b['qty'] += l0['qty']
                            b['cost'] += l0['qty'] * fill_px
                            fee = l0['qty'] * fill_px * taker
                            cash -= fee
                            b['fees'] += fee
                            b['filled'] += 1
                            b['taker_qty'] += l0['qty']
                            newfill = True
                        elif mode == 'market':
                            del baskets[s]
                            cool[s] = i + cfg['tp_cooldown_bars']
                            continue
            for lv in b['levels']:
                if lv['state'] == 'pending' and sgn * (adv - lv['price']) >= 0:
                    lv['state'] = 'filled'
                    b['qty'] += lv['qty']
                    b['cost'] += lv['qty'] * lv['price']
                    fee = lv['qty'] * lv['price'] * maker
                    cash -= fee
                    b['fees'] += fee
                    b['filled'] += 1
                    newfill = True
            if b['qty'] > 0:
                if b['open_i'] is None:
                    b['open_i'], b['open_t'] = i, t
                avg = b['cost'] / b['qty']
                tfrac = min(1.0, b['taker_qty'] / b['qty'])
                if newfill:
                    b['tp'] = bt.tp_price_for(avg, b['atr'], cfg, b['be'] or b['soft'] is not None,
                                              taker_frac=tfrac, side=side)
                    b['tp_from'] = i + 1
                if sgn * (adv - b['sl']) >= 0:
                    close_basket(s, b, i, t, b['sl'] * (1 + sgn * slip),
                                 'be_stop' if b['sl_be'] else 'sl', True)
                    continue
                # guard 'dekat likuidasi' bot: ditutup SEBELUM harga likuidasi
                near = min(liq_pct * (1 - cfg['near_liq_ratio']), max(liq_pct - cfg['near_liq_dist'], 0.0))
                liq_px = avg * (1 + sgn * near)
                if sgn * (adv - liq_px) >= 0:
                    close_basket(s, b, i, t, liq_px * (1 + sgn * slip), 'dekat_likuidasi', True)
                    continue
                if not newfill and i >= b['tp_from'] and sgn * (b['tp'] - fav) > 0:
                    close_basket(s, b, i, t, b['tp'], 'tp', False)
                    continue
                if not b['be'] and i - b['open_i'] >= cfg['be_after_bars']:
                    b['be'] = True
                    b['tp'] = bt.tp_price_for(avg, b['atr'], cfg, True, taker_frac=tfrac, side=side)
                    b['tp_from'] = i + 1
                # SL break-even saat floating profit (sama dengan be_stop_step di bot)
                px = F['c'][i]
                if cfg['be_profit_atr'] and not b['sl_be'] and sgn * (avg - px) >= cfg['be_profit_atr'] * b['atr']:
                    entry_fee = maker + tfrac * (taker - maker)
                    new_sl = avg * (1 - sgn * (entry_fee + bt.sl_cost_pct(cfg) + cfg['be_extra_pct']))
                    if sgn * (new_sl - px) > 0.1 * b['atr']:
                        b['sl'], b['sl_be'] = new_sl, True
                        for lv in b['levels']:
                            if lv['state'] == 'pending':
                                lv['state'] = 'cancelled'

        # ── 2. portofolio: equity, kill-switch, batas harian ──
        eq = mtm(t)
        peak = max(peak, eq)
        dd = (eq - peak) / peak
        max_dd_seen = min(max_dd_seen, dd)
        curve.append((t, eq))
        if dd <= -cfg['max_dd']:
            for s in list(baskets):
                i = mkt.idx[s].get(t)
                if i is not None:
                    if baskets[s]['qty'] > 0:
                        px = mkt.F[s]['c'][i] * (1 + bt.sgn_of(baskets[s]['side']) * slip)
                        close_basket(s, baskets[s], i, t, px, 'kill', True)
                    else:
                        del baskets[s]
                        # basket belum terisi: cukup dibatalkan
            halted = True
            continue
        dk = t // 86_400_000
        if dk != day_key:
            day_key, day_start, day_blocked = dk, eq, False
        if not day_blocked and day_start > 0 and (eq - day_start) / day_start <= -cfg['daily_loss_limit']:
            day_blocked = True
            if cfg['daily_action'] == 'close':
                for s in list(baskets):
                    i = mkt.idx[s].get(t)
                    if i is not None:
                        if baskets[s]['qty'] > 0:
                            px = mkt.F[s]['c'][i] * (1 + bt.sgn_of(baskets[s]['side']) * slip)
                            close_basket(s, baskets[s], i, t, px, 'daily', True)
                        else:
                            del baskets[s]

        # ── 3. keputusan di penutupan bar: batal level / entry baru ──
        cands = []
        for s in mkt.syms:
            i = mkt.idx[s].get(t)
            if i is None:
                continue
            b = baskets.get(s)
            sg = mkt.sig(s, i, cfg, b['side'] if b else None)
            if b:
                bsgn = bt.sgn_of(b['side'])
                adverse = (sg['shock'] or sg['hard_adverse']
                           or sg['regime_dir'] == bt.opp_side(b['side']))
                       # sama dengan adverse_reason() di sync_basket: gejolak / tren kuat melawan / rezim HTF berbalik
                pend = [lv for lv in b['levels'] if lv['state'] == 'pending']
                if b['qty'] > 0:
                    if pend and adverse:
                        for lv in pend:
                            lv['state'] = 'cancelled'
                    mode, rdir = cfg['soft_exit'], sg['regime_dir']
                    if mode == 'off':
                        continue
                    was = b['soft']
                    if rdir == bt.opp_side(b['side']) or (rdir is None and cfg['soft_exit_on_neutral']):
                        if was is None:
                            b['soft'] = i
                            for lv in b['levels']:
                                if lv['state'] == 'pending':
                                    lv['state'] = 'cancelled'
                    elif rdir == b['side']:
                        b['soft'] = None
                    if b['soft'] is not None and (mode == 'close' or (
                            mode == 'be_then_close' and i - b['soft'] >= cfg['soft_exit_bars'])):
                        close_basket(s, b, i, t, mkt.F[s]['c'][i] * (1 + bsgn * slip), 'soft_exit', True)
                    elif (was is None) != (b['soft'] is None):          # status berubah → TP dihitung ulang
                        b['tp'] = bt.tp_price_for(b['cost'] / b['qty'], b['atr'], cfg,
                                                  b['be'] or b['soft'] is not None,
                                                  taker_frac=min(1.0, b['taker_qty'] / b['qty']), side=b['side'])
                        b['tp_from'] = i + 1
                elif pend:
                    age = i - b['created_i']
                    if (age >= cfg['entry_ttl_bars'] or adverse
                            or bsgn * (sg['price'] - b['first_price']) < -cfg['entry_drift_atr'] * b['atr']):
                        del baskets[s]
                        cool[s] = i + cfg['tp_cooldown_bars']
                continue
            if (sg['ok'] and i >= cool.get(s, -1) and mkt.vol24[s][i] >= cfg['min_vol24_usdt']):
                cands.append((sg['score'] + min(math.log10(max(mkt.vol24[s][i], 1e6) / 1e6) * 5, 15), s, i, sg))
        free = cfg['max_symbols'] - len(baskets)
        if free > 0 and not day_blocked and not halted and cands:
            any_i = next(iter(i for _, _, i, _ in cands))
            if any_i >= blocked_until:
                cands.sort(key=lambda x: -x[0])
                info = {x[1]: (x[2], x[3]) for x in cands}
                taken = 0
                for s in bt.rank_by_perf(state, cfg, [x[1] for x in cands], now=t / 1000):
                    if taken >= free:
                        break
                    i, sg = info[s]
                    if cfg['funding_max'] and s in mkt.funding:
                        rows = mkt.funding[s]
                        k = bisect_right(rows, (t + bar_s * 1000, float('inf'))) - 1
                        if k >= 0:
                            gap = (rows[k][0] - rows[k - 1][0]) / 3_600_000 if k else 8.0
                            rate = rows[k][1] * 8.0 / (gap if 0 < gap <= 8 else 8.0)
                            if (rate if sg['side'] == 'long' else -rate) > cfg['funding_max']:
                                continue
                    inst = mkt.inst.get(s)
                    mult = bt.size_multiplier(cfg, mkt.reg_adx[s][i])
                    plan, _why = bt.sized_plan(sg['price'], sg['atr'], cfg, eq, inst, sg['side'], mult)
                    if not plan or plan['levels'][0]['qty'] * plan['levels'][0]['price'] < 5:
                        continue
                    taken += 1
                    baskets[s] = {'side': plan['side'],
                                  'levels': [{'price': x['price'], 'qty': x['qty'], 'state': 'pending'}
                                             for x in plan['levels']],
                                  'sl': plan['sl'], 'atr': plan['atr'], 'created_i': i,
                                  'first_price': plan['levels'][0]['price'], 'qty': 0.0, 'cost': 0.0,
                                  'fees': 0.0, 'funding': 0.0, 'filled': 0, 'open_i': None, 'open_t': None,
                                  'tp': None, 'tp_from': 0, 'be': False, 'sl_be': False, 'soft': None,
                                  'l0_done': False, 'taker_qty': 0.0}

    # sisa posisi di akhir data: tutup di harga terakhir
    if mkt.times and baskets:
        t = mkt.times[-1]
        for s in list(baskets):
            i = mkt.idx[s].get(t)
            b = baskets[s]
            if i is not None and b['qty'] > 0:
                close_basket(s, b, i, t, mkt.F[s]['c'][i], 'akhir_data', False)
    final = cash
    return {'equity0': equity0, 'final': final, 'trades': trades, 'curve': curve,
            'max_dd': max_dd_seen, 'halted': halted, 'bar_s': bar_s,
            'entry_mode': cfg['entry_mode'], 'regime_tf': mkt.htf}


# ═══════════════════════════════════════════════════════════════
# LAPORAN
# ═══════════════════════════════════════════════════════════════
def metrics(res, trades=None):
    tr = res['trades'] if trades is None else trades
    n = len(tr)
    wins = [x['net'] for x in tr if x['net'] > 0]
    loss = [x['net'] for x in tr if x['net'] <= 0]
    gp, gl = sum(wins), -sum(loss)
    return {'n': n, 'win': len(wins) / n if n else 0.0, 'net': sum(x['net'] for x in tr),
            'pf': (gp / gl) if gl > 0 else (float('inf') if gp > 0 else 0.0),
            'avg_win': gp / len(wins) if wins else 0.0, 'avg_loss': -gl / len(loss) if loss else 0.0,
            'sl': sum(1 for x in tr if x['reason'] != 'tp'),
            'bars': statistics.mean(x['bars'] for x in tr) if tr else 0.0}


def print_report(res, title='HASIL'):
    m = metrics(res)
    e0, e1 = res['equity0'], res['final']
    days = (res['curve'][-1][0] - res['curve'][0][0]) / 86_400_000 if len(res['curve']) > 1 else 0
    print(f"\n{'═' * 70}\n  {title}\n{'═' * 70}")
    print(f"  Periode           : {days:.1f} hari | {len(res['curve'])} bar")
    print(f"  Equity            : ${e0:.2f} → ${e1:.2f}  ({(e1 / e0 - 1):+.2%})")
    print(f"  Max drawdown      : {res['max_dd']:.2%}{'  ⛔ kill-switch aktif' if res['halted'] else ''}")
    print(f"  Basket selesai    : {m['n']} | menang {m['win']:.0%} | keluar bukan-TP {m['sl']}")
    print(f"  Profit factor     : {m['pf']:.2f} | rata-rata menang ${m['avg_win']:.3f} | "
          f"rata-rata rugi ${m['avg_loss']:.3f}")
    print(f"  Lama basket       : {m['bars']:.0f} bar rata-rata")
    nt = sum(1 for x in res['trades'] if x.get('taker_entry'))
    fees = sum(x.get('fees', 0.0) for x in res['trades'])
    print(f"  Entry level-1     : mode {res.get('entry_mode', '?')} | maker {m['n'] - nt} | "
          f"market {nt} | total fee ${fees:.3f}")
    if m['n'] and m['avg_loss'] < 0 and m['avg_win'] > 0:
        need = -m['avg_loss'] / (m['avg_win'] - m['avg_loss'])
        print(f"  Win-rate impas    : {need:.0%} (sekarang {m['win']:.0%})")
    why = {}
    for x in res['trades']:
        w = why.setdefault(x['reason'], [0, 0.0])
        w[0] += 1
        w[1] += x['net']
    print("  Cara keluar       : " + " | ".join(f"{k}: {v[0]}× {v[1]:+.2f}" for k, v in sorted(why.items())))
    print(f"  Funding dibayar   : ${sum(x.get('funding', 0.0) for x in res['trades']):+.3f} (negatif = diterima)")
    by = {}
    for x in res['trades']:
        d = by.setdefault(x['symbol'], [0, 0, 0.0])
        d[0] += 1
        d[1] += 1 if x['net'] > 0 else 0
        d[2] += x['net']
    print(f"\n  {'Aset':12s} {'Basket':>6s} {'Menang':>7s} {'Net $':>9s}")
    for s, (n, w, p) in sorted(by.items(), key=lambda kv: -kv[1][2]):
        print(f"  {s:12s} {n:>6d} {w / n:>7.0%} {p:>+9.3f}")
    lv = {}
    for x in res['trades']:
        lv.setdefault(x['levels'], [0, 0.0])
        lv[x['levels']][0] += 1
        lv[x['levels']][1] += x['net']
    print("\n  Level terisi → jumlah basket / net $: " +
          " | ".join(f"{k}: {v[0]}× {v[1]:+.2f}" for k, v in sorted(lv.items())))


def regime_share(mkt, t_from=None):
    """Persentase bar (semua aset, setelah t_from) per rezim: long / short / netral."""
    cnt = {'long': 0, 'short': 0, None: 0}
    for s in mkt.syms:
        ts = sorted(mkt.idx[s])
        for t in ts:
            if t_from and t < t_from:
                continue
            cnt[mkt.reg[s][mkt.idx[s][t]]] += 1
    tot = sum(cnt.values()) or 1
    return {k: v / tot for k, v in cnt.items()}


def print_side_report(res, mkt=None, t_from=None):
    by = {}
    for x in res['trades']:
        d = by.setdefault(x.get('side', 'short'), [0, 0, 0.0, 0])
        d[0] += 1
        d[1] += 1 if x['net'] > 0 else 0
        d[2] += x['net']
        d[3] += 1 if x['reason'] != 'tp' else 0
    print(f"\n  Per arah (rezim HTF {res.get('regime_tf', '?')}):")
    print(f"    {'arah':6s} {'basket':>6s} {'menang':>7s} {'keluar bukan-TP':>16s} {'net $':>9s}")
    for side in ('long', 'short'):
        n, w, p, sl = by.get(side, [0, 0, 0.0, 0])
        print(f"    {side:6s} {n:>6d} {(w / n if n else 0):>7.0%} {sl:>16d} {p:>+9.3f}")
    if mkt is not None:
        sh = regime_share(mkt, t_from)
        print(f"    Waktu rezim: long {sh['long']:.0%} | short {sh['short']:.0%} | netral/tidak trade {sh[None]:.0%}")


EXTRA = ({}, {})       # (instrumen, funding) untuk perbandingan rezim


def compare_regime(data, base_cfg, equity0, tfs):
    """Bandingkan beberapa REGIME_TF pada data, parameter, dan PERIODE yang identik.
    Periode dimulai setelah pemanasan EMA200 HTF terpanjang supaya adil."""
    bar_s = bt.granularity_to_seconds(base_cfg['granularity'])
    warm_s = 0
    for tf in tfs:
        c = copy.deepcopy(base_cfg)
        c['regime_tf'] = tf
        warm_s = max(warm_s, bt.regime_warmup(c) * bt.granularity_to_seconds(effective_regime_tf(c)))
    t0 = min(c[0]['t'] for c in data.values())
    t_end = max(c[-1]['t'] for c in data.values())
    t_start = t0 + (warm_s + bt.warmup_bars(base_cfg) * bar_s) * 1000
    if t_start >= t_end - 5 * 86_400_000:
        sys.exit(f"Data terlalu pendek untuk membandingkan {tfs}: pemanasan butuh ≈{warm_s / 86400:.1f} hari "
                 f"+ sisa periode uji. Tambah --days atau buang TF terpanjang.")
    print(f"\n{'═' * 96}\n  PERBANDINGAN REZIM HTF (data, parameter, periode identik; "
          f"mulai setelah pemanasan {warm_s / 86400:.1f} hari → {(t_end - t_start) / 86_400_000:.0f} hari diuji)\n{'═' * 96}")
    print(f"  {'rezim TF':<9s} {'long%':>6s} {'short%':>7s} {'netral%':>8s} | {'equity':>8s} {'maxDD':>7s} "
          f"{'basket':>7s} {'menang':>7s} {'PF':>5s} | {'net long':>9s} {'net short':>10s} {'SL':>4s}")
    for tf in tfs:
        cfg = copy.deepcopy(base_cfg)
        cfg['regime_tf'] = tf
        bt.normalize_cfg(cfg)
        mkt = Market(data, cfg, *EXTRA)
        sh = regime_share(mkt, t_start)
        res = run_backtest(mkt, cfg, equity0, t_from=t_start)
        m = metrics(res)
        nl = sum(x['net'] for x in res['trades'] if x.get('side') == 'long')
        ns = sum(x['net'] for x in res['trades'] if x.get('side') == 'short')
        pf = f"{m['pf']:.2f}" if m['pf'] != float('inf') else 'inf'
        print(f"  {tf:<9s} {sh['long']:>6.0%} {sh['short']:>7.0%} {sh[None]:>8.0%} | "
              f"{res['final'] / equity0 - 1:>+8.1%} {res['max_dd']:>7.1%} {m['n']:>7d} {m['win']:>7.0%} "
              f"{pf:>5s} | {nl:>+9.3f} {ns:>+10.3f} {m['sl']:>4d}")
    print("\n  Catatan: bandingkan KUALITAS (PF, maxDD, jumlah SL), bukan hanya return. Rezim yang lebih responsif\n"
          "  (TF kecil) menambah jumlah basket tetapi sering flip; selisih kecil antar-TF pada satu periode\n"
          "  bukan keunggulan nyata — cek juga walk-forward dan pastikan SETIAP arah punya cukup sampel.")


def compare_entry(mkt, base_cfg, equity0):
    """Jalankan semua mode entry pada data & sinyal yang sama (sinyal tidak bergantung mode)."""
    rows = [('limit_far', None), ('limit_near', None), ('market', None),
            ('hybrid', 0.3), ('hybrid', 0.6), ('hybrid', 0.9)]
    print(f"\n{'═' * 78}\n  PERBANDINGAN MODE ENTRY (data, sinyal, parameter lain identik)\n{'═' * 78}")
    print(f"  {'mode':<18s} {'equity':>8s} {'maxDD':>7s} {'basket':>7s} {'menang':>7s} "
          f"{'PF':>5s} {'market%':>8s} {'fee $':>8s}")
    for mode, prob in rows:
        cfg = copy.deepcopy(base_cfg)
        cfg['entry_mode'] = mode
        if prob is not None:
            cfg['bt_maker_fill_prob'] = prob
        bt.normalize_cfg(cfg)
        res = run_backtest(mkt, cfg, equity0)
        m = metrics(res)
        nt = sum(1 for x in res['trades'] if x.get('taker_entry'))
        fees = sum(x.get('fees', 0.0) for x in res['trades'])
        label = mode if prob is None else f"hybrid p={prob:.1f}"
        pf = f"{m['pf']:.2f}" if m['pf'] != float('inf') else 'inf'
        print(f"  {label:<18s} {res['final'] / equity0 - 1:>+8.1%} {res['max_dd']:>7.1%} {m['n']:>7d} "
              f"{m['win']:>7.0%} {pf:>5s} {(nt / m['n'] if m['n'] else 0):>8.0%} {fees:>8.3f}")
    print("\n  Catatan: p = ASUMSI porsi limit tipis yang terisi maker dalam jendela chase "
          "(BT_MAKER_FILL_PROB).\n  Ukur nilai sebenarnya dari log demo (jumlah entry maker vs '⚡ ... MARKET'), "
          "lalu isi di .env.\n  Selisih antar-mode yang kecil dibanding selisih antar-periode = bukan keunggulan nyata.")


def raw_grid():
    """Nilai grid asli dari .env, sebelum diterjemahkan oleh STRATEGY."""
    return {'grid_orders': bt._envi('GRID_ORDERS', 3), 'grid_mult': bt._envf('GRID_MULT', 1.5),
            'grid_weights': bt._envlist('GRID_WEIGHTS'), 'grid_steps': bt._envlist('GRID_STEPS')}


def compare_strategy(mkt, base_cfg, equity0, raw):
    """Semua strategi pada data, sinyal, dan parameter TP/SL yang sama."""
    names = ['martingale', 'fixed', 'single']
    if raw['grid_weights']:
        names.append('custom')
    print(f"\n  {'strategi':<12s} {'equity':>8s} {'maxDD':>7s} {'basket':>7s} {'menang':>7s} {'PF':>5s}")
    for name in names:
        cfg = copy.deepcopy(base_cfg)
        cfg.update(raw)
        cfg['strategy'] = name
        bt.normalize_cfg(cfg)
        cfg['max_dd'] = 1.0          # periode uji sama untuk semua
        res = run_backtest(mkt, cfg, equity0)
        m = metrics(res)
        print(f"  {name:<12s} {res['final'] / equity0 - 1:>+8.1%} {res['max_dd']:>7.1%} {m['n']:>7d} "
              f"{m['win']:>7.0%} {m['pf']:>5.2f}")
    print("\n  Kill-switch drawdown dimatikan di tabel ini. Lihat maxDD, bukan hanya return.")


def compare_features(mkt, base_cfg, equity0):
    """Tiap fitur diuji SENDIRIAN terhadap dasar (semua mati), lalu kombinasi dari .env/--set."""
    rows = [('dasar (semua mati)', {}),
            ('filter ketat', {'entry_filter': 'strict'}),
            ('soft exit: be', {'soft_exit': 'be'}),
            ('soft exit: close', {'soft_exit': 'close'}),
            ('soft exit: be_close', {'soft_exit': 'be_then_close'}),
            ('+netral: be', {'soft_exit': 'be', 'soft_exit_on_neutral': True}),
            ('+netral: close', {'soft_exit': 'close', 'soft_exit_on_neutral': True}),
            ('+netral: be_close', {'soft_exit': 'be_then_close', 'soft_exit_on_neutral': True}),
            ('funding 0.05%', {'funding_max': 0.0005}),
            ('performa simbol', {'symbol_perf': True}),
            ('sizing ADX', {'regime_sizing': True}),
            ('SL BE 0.6 ATR', {'be_profit_atr': 0.6}),
            ('sesuai .env/--set', None)]
    print(f"\n{'═' * 78}\n  PERBANDINGAN FITUR (data & parameter lain identik)\n{'═' * 78}")
    print(f"  {'varian':<20s} {'equity':>8s} {'maxDD':>7s} {'basket':>7s} {'menang':>7s} {'PF':>5s} {'net $':>8s}")
    for label, over in rows:
        cfg = copy.deepcopy(base_cfg)
        if over is not None:
            cfg.update(FEATURES_OFF)
            cfg.update(over)
        cfg['max_dd'] = 1.0       # kill-switch dimatikan agar semua varian menguji periode yang SAMA
        res = run_backtest(mkt, cfg, equity0)
        m = metrics(res)
        pf = f"{m['pf']:.2f}" if m['pf'] != float('inf') else 'inf'
        print(f"  {label:<20s} {res['final'] / equity0 - 1:>+8.1%} {res['max_dd']:>7.1%} {m['n']:>7d} "
              f"{m['win']:>7.0%} {pf:>5s} {m['net']:>+8.2f}")
    print("\n  Catatan: basket < 100 atau selisih PF kecil = belum bermakna. Cek ulang di periode & daftar aset lain\n"
          "  sebelum mengaktifkan. Kill-switch drawdown sengaja dimatikan di tabel ini; lihat kolom maxDD.")


def monte_carlo(res, runs=500):
    nets = [x['net'] for x in res['trades']]
    if len(nets) < 10:
        return
    rnd = random.Random(1)
    dds, finals = [], []
    for _ in range(runs):
        rnd.shuffle(nets)
        eq, pk, dd = res['equity0'], res['equity0'], 0.0
        for x in nets:
            eq += x
            pk = max(pk, eq)
            dd = min(dd, (eq - pk) / pk)
        dds.append(dd)
        finals.append(eq)
    dds.sort()
    finals.sort()
    print(f"\n  Monte Carlo ({runs}× acak urutan trade): DD median {dds[len(dds) // 2]:.1%} | "
          f"DD terburuk 5% {dds[int(len(dds) * 0.05)]:.1%} | equity akhir 5%: ${finals[int(len(finals) * 0.05)]:.2f}")


def walk_folds(res, k):
    curve = res['curve']
    if len(curve) < k * 10:
        return
    print(f"\n  Walk-forward {k} lipatan (parameter tetap):")
    seg = len(curve) // k
    for f in range(k):
        a, b = curve[f * seg][0], curve[min((f + 1) * seg, len(curve) - 1)][0]
        tr = [x for x in res['trades'] if a <= x['close_t'] < b]
        m = metrics(res, tr)
        e0 = curve[f * seg][1]
        e1 = curve[min((f + 1) * seg, len(curve) - 1)][1]
        print(f"    #{f + 1}: basket {m['n']:>3d} | menang {m['win']:.0%} | net ${m['net']:+.2f} | "
              f"perubahan equity {(e1 / e0 - 1):+.1%}")


def write_outputs(res):
    with open('backtest_trades.csv', 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['symbol', 'side', 'open_t', 'close_t', 'levels', 'avg', 'exit', 'reason', 'net', 'bars'])
        for x in res['trades']:
            w.writerow([x['symbol'], x.get('side', 'short'), x['open_t'], x['close_t'], x['levels'], f"{x['avg']:.8g}",
                        f"{x['exit']:.8g}", x['reason'], f"{x['net']:.6f}", x['bars']])
    with open('backtest_equity.csv', 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['t', 'equity'])
        w.writerows((t, f'{e:.6f}') for t, e in res['curve'])
    print("\n  File: backtest_trades.csv, backtest_equity.csv")


# ═══════════════════════════════════════════════════════════════
# OPTIMASI (train/test terpisah supaya tidak sekadar overfit)
# ═══════════════════════════════════════════════════════════════
def optimize(mkt, base_cfg, n_iter, equity0):
    rnd = random.Random(42)
    times = [t for t in mkt.times if t >= mkt.t_start]
    cut = times[int(len(times) * 0.6)]
    rows = []
    for k in range(n_iter):
        cfg = copy.deepcopy(base_cfg)
        if cfg['strategy'] in ('martingale', 'fixed'):
            cfg['grid_orders'] = rnd.choice([2, 3, 4])
        if cfg['strategy'] == 'martingale':
            cfg['grid_mult'] = round(rnd.uniform(1.0, 2.0), 2)
        cfg.update(grid_spacing_atr=round(rnd.uniform(0.7, 2.0), 2), tp_atr_mult=round(rnd.uniform(0.5, 1.5), 2),
                   sl_buffer_atr=round(rnd.uniform(1.0, 3.0), 2))
        bt.normalize_cfg(cfg)
        tr = run_backtest(mkt, cfg, equity0, t_to=cut)
        te = run_backtest(mkt, cfg, equity0, t_from=cut)
        mt, me = metrics(tr), metrics(te)
        score = (tr['final'] / equity0 - 1) / (abs(tr['max_dd']) + 0.05) if mt['n'] >= 15 else -9
        rows.append((score, cfg, tr, te, mt, me))
        print(f"\r  optimasi {k + 1}/{n_iter}", end='', flush=True)
    rows.sort(key=lambda r: -r[0])
    print("\n\n  TOP 5 (dipilih dari periode TRAIN, lalu dicek di periode TEST yang belum dilihat):")
    print(f"  {'orders':>6s} {'mult':>5s} {'spc':>5s} {'tp':>5s} {'slb':>5s} | {'TRAIN ret':>10s} {'DD':>6s} {'n':>4s} | "
          f"{'TEST ret':>9s} {'DD':>6s} {'n':>4s}")
    for score, cfg, tr, te, mt, me in rows[:5]:
        print(f"  {cfg['grid_orders']:>6d} {cfg['grid_mult']:>5.2f} {cfg['grid_spacing_atr']:>5.2f} "
              f"{cfg['tp_atr_mult']:>5.2f} {cfg['sl_buffer_atr']:>5.2f} | {tr['final'] / equity0 - 1:>+10.1%} "
              f"{tr['max_dd']:>6.1%} {mt['n']:>4d} | {te['final'] / equity0 - 1:>+9.1%} {te['max_dd']:>6.1%} {me['n']:>4d}")
    print("\n  ⚠ Pilih parameter yang untung di TRAIN *dan* TEST. Jika TEST jelek, itu overfit — jangan dipakai.")


# ═══════════════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════════════
def main():
    ap = argparse.ArgumentParser(description='Backtest multi-aset Bot-Tree v5 (long/short, rezim HTF)')
    ap.add_argument('--symbols', default='', help='BTCUSDT,ETHUSDT,... atau auto:N (top volume)')
    ap.add_argument('--days', type=int, default=60)
    ap.add_argument('--data-dir', default='data')
    ap.add_argument('--download', action='store_true', help='unduh data lalu simpan ke CSV')
    ap.add_argument('--synthetic', type=int, default=0, metavar='N', help='N aset data acak (uji alat)')
    ap.add_argument('--equity', type=float, default=None, help='modal awal (default = MODAL di .env)')
    ap.add_argument('--folds', type=int, default=4)
    ap.add_argument('--optimize', type=int, default=0, metavar='N')
    ap.add_argument('--compare-entry', action='store_true',
                    help='bandingkan mode entry (limit_far/limit_near/market/hybrid)')
    ap.add_argument('--compare-regime', nargs='?', const='15m,30m,1h', default=None, metavar='TF,TF,...',
                    help='bandingkan REGIME_TF pada data & periode identik (default 15m,30m,1h)')
    ap.add_argument('--compare-features', action='store_true', help='uji tiap fitur baru satu per satu')
    ap.add_argument('--compare-strategy', action='store_true', help='bandingkan martingale/fixed/single/custom')
    ap.add_argument('--set', action='append', default=[], metavar='KEY=VAL', help='override config, mis. grid_orders=4')
    a = ap.parse_args()

    cfg = copy.deepcopy(bt.CFG)
    cfg.update(raw_grid())
    for kv in a.set:
        k, v = kv.split('=', 1)
        if k not in cfg:
            sys.exit(f'config "{k}" tidak dikenal')
        if isinstance(cfg[k], list):
            cfg[k] = [x.strip().upper() for x in v.split(',') if x.strip()]
        elif isinstance(cfg[k], bool):
            cfg[k] = v.strip().lower() in ('1', 'true', 'yes', 'on')
        elif isinstance(cfg[k], (int, float)):
            f = float(v)                       # jangan potong desimal pada nilai default bulat
            cfg[k] = int(f) if isinstance(cfg[k], int) and f.is_integer() else f
        else:
            cfg[k] = v.lower() if k in ('entry_filter', 'soft_exit', 'entry_mode', 'daily_action', 'strategy') else v
    raw = {k: cfg[k] for k in raw_grid()}       # simpan sebelum diterjemahkan STRATEGY
    bt.normalize_cfg(cfg)
    gran = cfg['granularity']
    equity0 = a.equity or cfg['capital_usdt']

    data, inst, funding = {}, {}, {}
    if a.synthetic:
        data = synthetic_data(a.synthetic, 12_000, gran)
        print(f"⚠ DATA SINTETIS ({a.synthetic} aset) — hanya menguji alat, hasilnya BUKAN bukti profit.")
    else:
        syms = []
        inst = load_instruments(a.data_dir, a.download)
        if not inst:
            print("  ⚠ spesifikasi kontrak tidak terbaca — presisi/min order & filter RWA tidak diterapkan")
        if a.symbols.startswith('auto'):
            n = int(a.symbols.split(':')[1]) if ':' in a.symbols else 15
            syms = top_symbols(n, cfg, inst)
            print(f"Top volume: {syms}")
        elif a.symbols:
            syms = [s.strip().upper() for s in a.symbols.split(',') if s.strip()]
        else:
            syms = sorted(p.name.rsplit('_', 1)[0] for p in Path(a.data_dir).glob(f'*_{gran}.csv'))
        if not syms:
            sys.exit('Tidak ada aset. Pakai --symbols ... --download, atau taruh CSV di data/.')
        for s in syms:
            p = csv_path(a.data_dir, s, gran)
            if a.download or not p.exists():
                print(f"  unduh {s} ({a.days} hari)...", end=' ', flush=True)
                cs = download_symbol(s, a.days, gran)
                print(f"{len(cs)} candle")
                if len(cs) > 200:
                    save_csv(p, cs)
            if p.exists():
                data[s] = load_csv(p)
        if data:
            funding = funding_data(a.data_dir, sorted(data), a.days, a.download)
    data = {s: c for s, c in data.items() if len(c) > bt.warmup_bars(cfg) + 200}
    if not data:
        sys.exit('Data tidak cukup. Cek koneksi/unduhan atau gunakan CSV (kolom: t,o,h,l,c,v,q).')
    print(f"Aset: {len(data)} | TF {gran} | modal ${equity0:.2f} | lev {cfg['leverage']}x | "
          f"{cfg['strategy']} {cfg['grid_orders']} order {cfg['grid_weights']} | slot {cfg['max_symbols']} | entry {cfg['entry_mode']}")

    global EXTRA
    EXTRA = (inst, funding)
    if a.compare_regime:
        compare_regime(data, cfg, equity0, [x.strip() for x in a.compare_regime.split(',') if x.strip()])
        return
    mkt = Market(data, cfg, inst, funding)
    warm_days = bt.regime_warmup(cfg) * bt.granularity_to_seconds(mkt.htf) / 86400
    span_days = (max(c[-1]['t'] for c in data.values()) - min(c[0]['t'] for c in data.values())) / 86_400_000
    print(f"Rezim HTF {mkt.htf} (EMA{cfg['regime_ema_fast']}/{cfg['regime_ema_slow']}, ADX≥{cfg['regime_adx_min']:g}, "
          f"konfirmasi {cfg['regime_confirm_bars']} bar) | pemanasan ≈{warm_days:.1f} hari dari ±{span_days:.0f} hari data")
    if span_days < warm_days + 14:
        print(f"  ⚠ data hanya ±{span_days:.0f} hari: terlalu sedikit waktu setelah pemanasan rezim — tambah --days")
    if a.compare_strategy:
        compare_strategy(mkt, cfg, equity0, raw)
        return
    if a.compare_features:
        compare_features(mkt, cfg, equity0)
        return
    if a.compare_entry:
        compare_entry(mkt, cfg, equity0)
        return
    if a.optimize:
        optimize(mkt, cfg, a.optimize, equity0)
        return
    res = run_backtest(mkt, cfg, equity0)
    print_report(res)
    print_side_report(res, mkt)
    walk_folds(res, a.folds)
    monte_carlo(res)
    write_outputs(res)


if __name__ == '__main__':
    main()
