"""
============================================================
BACKTEST-TREE v4 — backtest MULTI-ASET untuk Bot-Tree.py
============================================================
Memakai fungsi strategi yang SAMA dengan bot (signal_at, plan_basket,
tp_price_for, aturan pengaman) sehingga hasil sebanding dengan live.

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
  • Bila dalam satu bar level terisi, TP baru aktif bar berikutnya.
  • Bila SL dan TP tersentuh di bar yang sama → dianggap SL dulu.
  • TP hanya terisi bila harga MENEMBUS level (low < tp), bukan sekadar menyentuh.
  • Funding rate diabaikan.  Satu portofolio: equity, slot, batas harian & kill-switch dibagi semua aset.

Contoh:
  python backtest_tree.py --download --symbols auto:15 --days 60
  python backtest_tree.py --symbols BTCUSDT,ETHUSDT,SOLUSDT --days 60
  python backtest_tree.py --data-dir data --folds 4
  python backtest_tree.py --optimize 60
  python backtest_tree.py --synthetic 6        # uji alat saja, BUKAN bukti profit
  python backtest_tree.py --set grid_orders=4 --set tp_atr_mult=1.0
  python backtest_tree.py --compare-entry      # bandingkan mode entry pada data & sinyal yang sama
"""
import argparse
import copy
import csv
import importlib.util
import math
import random
import statistics
import sys
import time
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('bot_tree', HERE / 'Bot-Tree.py')
bt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bt)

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


def top_symbols(n, min_vol):
    data = public_get('/api/v3/market/tickers', {'category': 'USDT-FUTURES'})
    rows = []
    for t in bt._as_list(data):
        s = t.get('symbol', '')
        if s.endswith('USDT') and s[:-4] not in bt.STABLECOIN and bt._f(t.get('turnover24h')) >= min_vol:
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
class Market:
    """Fitur & sinyal per aset, dihitung sekali (kausal) lalu di-cache."""

    def __init__(self, data, cfg):
        self.cfg = cfg
        self.syms = sorted(data)
        self.F, self.idx, self.vol24, self.sig_cache = {}, {}, {}, {}
        bars_day = max(1, int(86400 / bt.granularity_to_seconds(cfg['granularity'])))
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
        self.times = sorted({t for s in self.syms for t in self.idx[s]})

    def sig(self, s, i, cfg):
        key = (s, i)
        v = self.sig_cache.get(key)
        if v is None:
            v = bt.signal_at(self.F[s], i, cfg)
            self.sig_cache[key] = v
        return v


def run_backtest(mkt, cfg, equity0=100.0, t_from=None, t_to=None):
    bar_s = bt.granularity_to_seconds(cfg['granularity'])
    maker, taker = cfg['maker_bps'] / 1e4, cfg['taker_bps'] / 1e4
    slip = cfg['slippage_bps'] / 1e4
    lev = cfg['leverage']
    liq_pct = max(1.0 / lev - 0.005, 0.002)

    cash = equity0
    peak = equity0
    baskets, cool, trades, curve = {}, {}, [], []
    consec, blocked_until = 0, -1
    day_key, day_start, day_blocked = None, equity0, False
    halted = False
    max_dd_seen = 0.0

    def mtm(t):
        eq = cash
        for s, b in baskets.items():
            i = mkt.idx[s].get(t)
            if b['qty'] > 0 and i is not None:
                eq += (b['cost'] / b['qty'] - mkt.F[s]['c'][i]) * b['qty']
        return eq

    def close_basket(s, b, i, t, px, kind, taker_exit):
        nonlocal cash, consec, blocked_until
        pnl = (b['cost'] / b['qty'] - px) * b['qty']
        fee = px * b['qty'] * (taker if taker_exit else maker)
        cash += pnl - fee
        net = pnl - fee - b['fees']
        trades.append({'symbol': s, 'open_t': b['open_t'], 'close_t': t, 'levels': b['filled'],
                       'avg': b['cost'] / b['qty'], 'exit': px, 'reason': kind, 'net': net,
                       'bars': i - b['open_i'], 'taker_entry': b['taker_qty'] > 0,
                       'fees': fee + b['fees']})
        if kind == 'tp':
            consec = 0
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
            h, lo = F['h'][i], F['l'][i]
            if i <= b['created_i']:
                continue
            newfill = False
            if not b['l0_done']:
                b['l0_done'] = True
                l0, mode = b['levels'][0], cfg['entry_mode']
                if mode in ('market', 'hybrid') and l0['state'] == 'pending':
                    maker_ok = False
                    if mode == 'hybrid' and h >= l0['price']:
                        rnd = random.Random(f"{s}|{b['created_i']}")
                        maker_ok = rnd.random() < cfg['bt_maker_fill_prob']
                    if not maker_ok:
                        px_ref = F['o'][i]
                        if px_ref >= l0['price'] * (1 - cfg['entry_max_slip_bps'] / 1e4):
                            fill_px = px_ref * (1 - slip)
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
                if lv['state'] == 'pending' and h >= lv['price']:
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
                    b['tp'] = bt.tp_price_for(avg, b['atr'], cfg, b['be'], taker_frac=tfrac)
                    b['tp_from'] = i + 1
                if h >= b['sl']:
                    close_basket(s, b, i, t, b['sl'] * (1 + slip), 'sl', True)
                    continue
                if h >= avg * (1 + liq_pct):
                    close_basket(s, b, i, t, avg * (1 + liq_pct), 'liq', True)
                    continue
                if not newfill and i >= b['tp_from'] and lo < b['tp']:
                    close_basket(s, b, i, t, b['tp'], 'tp', False)
                    continue
                if not b['be'] and i - b['open_i'] >= cfg['be_after_bars']:
                    b['be'] = True
                    b['tp'] = bt.tp_price_for(avg, b['atr'], cfg, True, taker_frac=tfrac)
                    b['tp_from'] = i + 1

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
                        close_basket(s, baskets[s], i, t, mkt.F[s]['c'][i] * (1 + slip), 'kill', True)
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
                            close_basket(s, baskets[s], i, t, mkt.F[s]['c'][i] * (1 + slip), 'daily', True)
                        else:
                            del baskets[s]

        # ── 3. keputusan di penutupan bar: batal level / entry baru ──
        cands = []
        for s in mkt.syms:
            i = mkt.idx[s].get(t)
            if i is None:
                continue
            sg = mkt.sig(s, i, cfg)
            b = baskets.get(s)
            if b:
                pend = [lv for lv in b['levels'] if lv['state'] == 'pending']
                if b['qty'] > 0:
                    if pend and (sg['shock'] or sg['hard_bull']):
                        for lv in pend:
                            lv['state'] = 'cancelled'
                elif pend:
                    age = i - b['created_i']
                    if (age >= cfg['entry_ttl_bars'] or sg['shock'] or sg['hard_bull']
                            or sg['price'] < b['first_price'] - cfg['entry_drift_atr'] * b['atr']):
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
                for _, s, i, sg in cands[:free]:
                    budget = eq * cfg['usable_pct'] / cfg['max_symbols']
                    plan, _why = bt.plan_basket(sg['price'], sg['atr'], cfg, eq, budget, None)
                    if not plan or plan['levels'][0]['qty'] * plan['levels'][0]['price'] < 5:
                        continue
                    baskets[s] = {'levels': [{'price': x['price'], 'qty': x['qty'], 'state': 'pending'}
                                             for x in plan['levels']],
                                  'sl': plan['sl'], 'atr': plan['atr'], 'created_i': i,
                                  'first_price': plan['levels'][0]['price'], 'qty': 0.0, 'cost': 0.0,
                                  'fees': 0.0, 'filled': 0, 'open_i': None, 'open_t': None,
                                  'tp': None, 'tp_from': 0, 'be': False,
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
            'entry_mode': cfg['entry_mode']}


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
        w.writerow(['symbol', 'open_t', 'close_t', 'levels', 'avg', 'exit', 'reason', 'net', 'bars'])
        for x in res['trades']:
            w.writerow([x['symbol'], x['open_t'], x['close_t'], x['levels'], f"{x['avg']:.8g}",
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
    times = mkt.times
    cut = times[int(len(times) * 0.6)]
    rows = []
    for k in range(n_iter):
        cfg = copy.deepcopy(base_cfg)
        cfg.update(grid_orders=rnd.choice([2, 3, 4]), grid_mult=round(rnd.uniform(1.0, 2.0), 2),
                   grid_spacing_atr=round(rnd.uniform(0.7, 2.0), 2), tp_atr_mult=round(rnd.uniform(0.5, 1.5), 2),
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
    ap = argparse.ArgumentParser(description='Backtest multi-aset Bot-Tree v4')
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
    ap.add_argument('--set', action='append', default=[], metavar='KEY=VAL', help='override config, mis. grid_orders=4')
    a = ap.parse_args()

    cfg = copy.deepcopy(bt.CFG)
    for kv in a.set:
        k, v = kv.split('=', 1)
        if k not in cfg:
            sys.exit(f'config "{k}" tidak dikenal')
        cfg[k] = type(cfg[k])(float(v)) if isinstance(cfg[k], (int, float)) and not isinstance(cfg[k], bool) else v
    bt.normalize_cfg(cfg)
    gran = cfg['granularity']
    equity0 = a.equity or cfg['capital_usdt']

    data = {}
    if a.synthetic:
        data = synthetic_data(a.synthetic, 12_000, gran)
        print(f"⚠ DATA SINTETIS ({a.synthetic} aset) — hanya menguji alat, hasilnya BUKAN bukti profit.")
    else:
        syms = []
        if a.symbols.startswith('auto'):
            n = int(a.symbols.split(':')[1]) if ':' in a.symbols else 15
            syms = top_symbols(n, cfg['min_vol24_usdt'])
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
    data = {s: c for s, c in data.items() if len(c) > bt.warmup_bars(cfg) + 200}
    if not data:
        sys.exit('Data tidak cukup. Cek koneksi/unduhan atau gunakan CSV (kolom: t,o,h,l,c,v,q).')
    print(f"Aset: {len(data)} | TF {gran} | modal ${equity0:.2f} | lev {cfg['leverage']}x | "
          f"grid {cfg['grid_orders']}×{cfg['grid_mult']} | slot {cfg['max_symbols']} | entry {cfg['entry_mode']}")

    mkt = Market(data, cfg)
    if a.compare_entry:
        compare_entry(mkt, cfg, equity0)
        return
    if a.optimize:
        optimize(mkt, cfg, a.optimize, equity0)
        return
    res = run_backtest(mkt, cfg, equity0)
    print_report(res)
    walk_folds(res, a.folds)
    monte_carlo(res)
    write_outputs(res)


if __name__ == '__main__':
    main()
