#!/usr/bin/env python3
"""Uji ide: BREAKOUT mengikuti tren, TF 1H / 4H, satu entry, risiko tetap. Terpisah dari Bot-Tree.
Tidak memakai API key dan tidak mengirim order apa pun.

  python uji_breakout.py                 # unduh 2 tahun (sekali), lalu uji
  python uji_breakout.py --days 365
  python uji_breakout.py --acak          # data acak, hanya untuk cek skrip jalan
"""
import argparse, csv, json, math, random, sys, time, urllib.parse, urllib.request
from pathlib import Path

# ── DITETAPKAN SEBELUM MENGUJI — jangan diubah setelah melihat hasil ──
SYMBOLS = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'XRPUSDT', 'BCHUSDT', 'DOGEUSDT',
           'LINKUSDT', 'ADAUSDT', 'LTCUSDT', 'BNBUSDT', 'AVAXUSDT', 'DOTUSDT']
VARIANTS = [(tf, n, k) for tf in ('1H', '4H') for n in (20, 55) for k in (2.0, 3.0)]
RISK, MAX_POS, LEV_CAP = 0.005, 4, 3.0          # risiko 0,5% per trade
FEE, SLIP = 0.0006, 0.0003                      # taker + slippage, per sisi
FUNDING_8H = 0.0001                             # dibebankan terus (konservatif)
TRAIN_PART = 2 / 3                              # sisanya TEST, tidak dipakai memilih
MIN_PF, MAX_DD, MAX_LOSS_WIN = 1.2, 0.20, 3.0
MIN_N_TRAIN, MIN_N_TEST = 100, 50
HOUR = 3_600_000


def get(params):
    url = 'https://api.bitget.com/api/v3/market/history-candles?' + urllib.parse.urlencode(params)
    err = None
    for i in range(5):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'uji-breakout'})
            with urllib.request.urlopen(req, timeout=20) as r:
                j = json.load(r)
            if str(j.get('code')) == '00000':
                return j.get('data') or []
            err = j.get('msg')
        except Exception as e:
            err = e
        time.sleep(1 + i)
    raise RuntimeError(f'unduhan gagal: {err}')


def download(symbol, days):
    now = int(time.time() * 1000)
    end, start, got = now, now - days * 24 * HOUR, {}
    while end > start:
        rows = get({'category': 'USDT-FUTURES', 'symbol': symbol, 'interval': '1H', 'limit': 100,
                    'startTime': end - 100 * HOUR, 'endTime': end})
        ts = [int(r[0]) for r in rows if int(r[0]) < end]
        if not ts:
            break
        for r in rows:
            got[int(r[0])] = [int(r[0])] + [float(x) for x in r[1:5]]
        end = min(ts)
        time.sleep(0.07)
    return [got[t] for t in sorted(got) if start <= t <= now - HOUR]


def load(symbol, days, folder):
    p = Path(folder) / f'{symbol}_1H_{days}d.csv'
    if p.exists():
        with p.open() as f:
            return [[int(r[0])] + [float(x) for x in r[1:]] for r in csv.reader(f)]
    print(f'  unduh {symbol}...', end=' ', flush=True)
    rows = download(symbol, days)
    print(f'{len(rows)} candle')
    if rows:
        p.parent.mkdir(exist_ok=True)
        with p.open('w', newline='') as f:
            csv.writer(f).writerows(rows)
    return rows


def to_4h(c):
    groups = {}
    for r in c:
        groups.setdefault(r[0] // (4 * HOUR), []).append(r)
    return [[k * 4 * HOUR, g[0][1], max(x[2] for x in g), min(x[3] for x in g), g[-1][4]]
            for k, g in sorted(groups.items()) if len(g) == 4]


def signals(c, n):
    """Per bar i (hanya memakai data sampai penutupan i): (atr, arah, kekuatan)."""
    out, atr, ema = [], None, None
    for i, (t, o, h, l, cl) in enumerate(c):
        prev = c[i - 1][4] if i else o
        tr = max(h - l, abs(h - prev), abs(l - prev))
        atr = tr if atr is None else atr + (tr - atr) / 14
        ema = cl if ema is None else ema + (cl - ema) * 2 / 201
        side, power = 0, 0.0
        if i >= 200 and atr > 0:
            hi = max(x[2] for x in c[i - n:i])
            lo = min(x[3] for x in c[i - n:i])
            if cl > hi and cl > ema:
                side, power = 1, (cl - hi) / atr
            elif cl < lo and cl < ema:
                side, power = -1, (lo - cl) / atr
        out.append((atr, side, power))
    return out


def simulate(data, tf, n, k, t0, t1):
    bar = HOUR if tf == '1H' else 4 * HOUR
    series = {s: (c if tf == '1H' else to_4h(c)) for s, c in data.items()}
    idx = {s: {r[0]: i for i, r in enumerate(c)} for s, c in series.items()}
    sig = {s: signals(c, n) for s, c in series.items()}
    times = sorted({r[0] for c in series.values() for r in c if t0 <= r[0] < t1})
    cash, peak, dd, pos, pending, trades, last = 1000.0, 1000.0, 0.0, {}, [], [], {}

    def close(s, price):
        nonlocal cash
        p = pos.pop(s)
        px = price * (1 - p['d'] * SLIP)
        gross = p['d'] * (px - p['entry']) * p['q']
        fee = px * p['q'] * FEE
        cash += gross - fee
        net = gross - fee - p['cost']
        trades.append({'s': s, 'd': p['d'], 'net': net, 'r': net / p['risk']})

    for t in times:
        # 1) entry di harga BUKA bar setelah sinyal
        for _, s, d, atr in sorted(pending, reverse=True):
            i = idx[s].get(t)
            if i is None or s in pos or len(pos) >= MAX_POS:
                continue
            entry = series[s][i][1] * (1 + d * SLIP)
            equity = cash + sum(p['d'] * (last[x] - p['entry']) * p['q'] for x, p in pos.items())
            q = min(equity * RISK / (k * atr), equity * LEV_CAP / MAX_POS / entry)
            if q <= 0:
                continue
            cash -= entry * q * FEE
            pos[s] = {'d': d, 'q': q, 'entry': entry, 'stop': entry - d * k * atr, 'best': entry,
                      'cost': entry * q * FEE, 'risk': equity * RISK}
        pending = []
        # 2) stop & trailing
        for s in list(series):
            i = idx[s].get(t)
            if i is None:
                continue
            _, o, h, l, cl = series[s][i]
            last[s] = cl
            atr, side, power = sig[s][i]
            p = pos.get(s)
            if p:
                d = p['d']
                if (d == 1 and l <= p['stop']) or (d == -1 and h >= p['stop']):
                    close(s, min(o, p['stop']) if d == 1 else max(o, p['stop']))   # gap = harga buka
                    continue
                f = cl * p['q'] * FUNDING_8H * bar / (8 * HOUR)
                cash -= f
                p['cost'] += f
                p['best'] = max(p['best'], cl) if d == 1 else min(p['best'], cl)
                new = p['best'] - d * k * atr
                p['stop'] = max(p['stop'], new) if d == 1 else min(p['stop'], new)
            elif side and t + bar < t1:
                pending.append((power, s, side, atr))
        equity = cash + sum(p['d'] * (last[x] - p['entry']) * p['q'] for x, p in pos.items())
        peak = max(peak, equity)
        dd = max(dd, 1 - equity / peak)
    for s in list(pos):
        close(s, last[s])
    return stats(trades, cash, dd)


def stats(trades, final, dd):
    win = [x['net'] for x in trades if x['net'] > 0]
    loss = [-x['net'] for x in trades if x['net'] <= 0]
    n = len(trades)
    return {'n': n, 'ret': final / 1000 - 1, 'dd': dd,
            'pf': sum(win) / sum(loss) if sum(loss) else 0.0,
            'wr': len(win) / n if n else 0.0,
            'avg_w': sum(win) / len(win) if win else 0.0,
            'avg_l': sum(loss) / len(loss) if loss else 0.0,
            'long': sum(x['net'] for x in trades if x['d'] == 1),
            'short': sum(x['net'] for x in trades if x['d'] == -1)}


def line(name, r):
    return (f"{name:<14s} ret {r['ret']:+7.1%}  DD {r['dd']:5.1%}  trade {r['n']:>5d}  menang {r['wr']:4.0%}  "
            f"PF {r['pf']:.2f}  long {r['long']:+.0f} short {r['short']:+.0f}")


def passes(r, min_n):
    return (r['n'] >= min_n and r['pf'] > MIN_PF and r['dd'] <= MAX_DD
            and r['avg_l'] <= MAX_LOSS_WIN * r['avg_w'])


def random_data(days, seed=7):
    """Jalan acak halus (60 langkah per jam) agar high/low realistis. Tidak ada tren asli."""
    rng, out = random.Random(seed), {}
    for s in SYMBOLS[:6]:
        px, rows = 100.0, []
        for i in range(days * 24):
            path = [px]
            for _ in range(60):
                path.append(path[-1] * math.exp(rng.gauss(0, 0.0009)))
            px = path[-1]
            rows.append([i * HOUR, path[0], max(path), min(path), px])
        out[s] = rows
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--days', type=int, default=730)
    ap.add_argument('--data-dir', default='data_1h')
    ap.add_argument('--acak', action='store_true')
    a = ap.parse_args()
    if a.acak:
        data = random_data(a.days)
    else:
        data = {}
        for s in SYMBOLS:
            try:
                rows = load(s, a.days, a.data_dir)
            except Exception as e:
                print(f'  {s}: {e}')
                continue
            if len(rows) >= a.days * 24 * 0.8:
                data[s] = rows
            else:
                print(f'  {s} dilewati: data hanya {len(rows)} candle')
    if len(data) < 4:
        sys.exit('Data tidak cukup (minimal 4 aset dengan riwayat lengkap).')
    t0 = min(c[0][0] for c in data.values())
    t1 = max(c[-1][0] for c in data.values()) + HOUR
    mid = int(t0 + (t1 - t0) * TRAIN_PART)

    print(f'\nAset {len(data)} | risiko {RISK:.1%}/trade | maks {MAX_POS} posisi')
    print('\nTRAIN (dipakai memilih)')
    train = {}
    for v in VARIANTS:
        train[v] = simulate(data, *v, t0, mid)
        print(line(f'{v[0]} N{v[1]} k{v[2]:g}', train[v]), flush=True)
    ok = [v for v in VARIANTS if passes(train[v], MIN_N_TRAIN)]
    if not ok:
        print('\nTIDAK LULUS: tidak ada varian yang memenuhi syarat di TRAIN. TEST tidak dibuka.')
        return
    best = max(ok, key=lambda v: train[v]['pf'])
    test = simulate(data, *best, mid, t1)
    print('\nTEST (hanya varian terpilih)')
    print(line(f'{best[0]} N{best[1]} k{best[2]:g}', test))
    print('\nLULUS — lanjut demo 2-3 bulan.' if passes(test, MIN_N_TEST) else '\nTIDAK LULUS di TEST.')
    print('Jangan menyetel ulang lalu menguji TEST yang sama lagi; hasilnya tidak lagi jujur.')


if __name__ == '__main__':
    main()
