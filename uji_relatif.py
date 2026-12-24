#!/usr/bin/env python3
"""Uji ide: KEKUATAN RELATIF mingguan (long 3 terkuat, short 3 terlemah). Tidak mengirim order.
Taruh sefolder dengan uji_breakout.py (data di data_1h/ dipakai ulang).

  python uji_relatif.py          # pakai data 2 tahun yang sudah diunduh
  python uji_relatif.py --acak   # data acak, hanya untuk cek skrip
"""
import argparse, math, random, sys
import uji_breakout as u

# ── DIKUNCI SEBELUM DIUJI — satu aturan, tanpa varian ──
LOOKBACK_DAYS, N_SIDE = 30, 3       # peringkat 30 hari; 3 long, 3 short
GROSS = 1.0                         # total nilai posisi = 1x equity, tiap posisi 1/6
COST = u.FEE + u.SLIP               # per sisi, hanya atas bagian posisi yang berubah
FUNDING_8H = u.FUNDING_8H           # dibebankan pada sisi long; short tidak dianggap menerima
TRAIN_PART = 2 / 3
MIN_PF, MAX_DD, MAX_LOSS_WIN = 1.2, 0.20, 3.0
MIN_WEEKS_TRAIN, MIN_WEEKS_TEST = 60, 25
RANDOM_RUNS, MIN_BEAT = 500, 0.95   # harus mengalahkan 95% peringkat acak
HOUR, DAY = u.HOUR, 24 * u.HOUR


def prepare(data):
    """Jam yang dimiliki semua aset, dan indeks tiap Senin 00:00 UTC."""
    maps = {s: {r[0]: (r[1], r[4]) for r in c} for s, c in data.items()}
    times = sorted(set.intersection(*(set(m) for m in maps.values())))
    mondays = [i for i, t in enumerate(times)
               if t % DAY == 0 and (t // DAY + 3) % 7 == 0 and i and t - times[0] >= LOOKBACK_DAYS * DAY]
    return maps, times, mondays


def rank_by_momentum(maps, times, i):
    now = times[i - 1]                                   # hanya data SEBELUM Senin 00:00
    past = now - LOOKBACK_DAYS * DAY
    score = {s: m[now][1] / m[past][1] - 1 for s, m in maps.items() if past in m}
    return sorted(score, key=score.get, reverse=True)


def simulate(prep, weeks, rng=None):
    maps, times, mondays = prep
    equity = peak = 1000.0
    dd, qty, rets = 0.0, {}, []
    for w in weeks:
        i, j = mondays[w], mondays[w + 1]
        order = rank_by_momentum(maps, times, i)
        if rng:
            rng.shuffle(order)
        if len(order) < 2 * N_SIDE:
            continue
        price = {s: maps[s][times[i]][0] for s in maps}
        each = equity * GROSS / (2 * N_SIDE)
        new = {s: each / price[s] for s in order[:N_SIDE]}
        new.update({s: -each / price[s] for s in order[-N_SIDE:]})
        start = equity
        equity -= sum(abs(new.get(s, 0) - qty.get(s, 0)) * price[s] for s in maps) * COST
        qty, base = new, equity
        marks = [times[k] for k in range(i + 23, j, 24)]  # nilai harian untuk drawdown
        for t in marks:
            value = base + sum(q * (maps[s][t][1] - price[s]) for s, q in qty.items())
            peak = max(peak, value)
            dd = max(dd, 1 - value / peak)
        end = {s: maps[s][times[j]][0] for s in qty}
        funding = sum(q * price[s] for s, q in qty.items() if q > 0) * FUNDING_8H * (times[j] - times[i]) / (8 * HOUR)
        equity = base + sum(q * (end[s] - price[s]) for s, q in qty.items()) - funding
        peak = max(peak, equity)
        dd = max(dd, 1 - equity / peak)
        rets.append(equity / start - 1)
    win = [r for r in rets if r > 0]
    loss = [-r for r in rets if r <= 0]
    return {'n': len(rets), 'ret': equity / 1000 - 1, 'dd': dd,
            'pf': sum(win) / sum(loss) if sum(loss) else 0.0,
            'wr': len(win) / len(rets) if rets else 0.0,
            'avg_w': sum(win) / len(win) if win else 0.0,
            'avg_l': sum(loss) / len(loss) if loss else 0.0}


def judge(prep, weeks, name, min_weeks):
    r = simulate(prep, weeks)
    rng = random.Random(1)
    beat = sum(r['pf'] > simulate(prep, weeks, rng)['pf'] for _ in range(RANDOM_RUNS)) / RANDOM_RUNS
    print(f"\n{name}: ret {r['ret']:+.1%} | DD {r['dd']:.1%} | {r['n']} minggu | menang {r['wr']:.0%} | "
          f"PF {r['pf']:.2f} | mengalahkan {beat:.0%} peringkat acak")
    return (r['n'] >= min_weeks and r['pf'] > MIN_PF and r['dd'] <= MAX_DD
            and r['avg_l'] <= MAX_LOSS_WIN * r['avg_w'] and beat >= MIN_BEAT)


def run(data):
    prep = prepare(data)
    total = len(prep[2]) - 1
    cut = int(total * TRAIN_PART)
    print(f'Aset {len(data)} | {total} minggu | long {N_SIDE} / short {N_SIDE} | lookback {LOOKBACK_DAYS} hari')
    if not judge(prep, range(cut), 'TRAIN', MIN_WEEKS_TRAIN):
        print('\nTIDAK LULUS di TRAIN. TEST tidak dibuka.')
    elif judge(prep, range(cut, total), 'TEST', MIN_WEEKS_TEST):
        print('\nLULUS. Lanjut demo 2-3 bulan.')
    else:
        print('\nTIDAK LULUS di TEST.')


def fake(seed, drift):
    """12 aset acak per jam; drift > 0 memberi tiap aset tren tetap yang berbeda."""
    rng, out = random.Random(seed), {}
    for k, s in enumerate(u.SYMBOLS):
        px, rows, mu = 100.0, [], (k - 5.5) * drift
        for i in range(730 * 24):
            o = px
            px *= math.exp(mu + rng.gauss(0, 0.007))
            rows.append([i * HOUR, o, max(o, px), min(o, px), px])
        out[s] = rows
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--acak', action='store_true')
    ap.add_argument('--data-dir', default='data_1h')
    a = ap.parse_args()
    if a.acak:
        return run(fake(7, 0.0))
    data = {}
    for s in u.SYMBOLS:
        try:
            rows = u.load(s, 730, a.data_dir)
        except Exception as e:
            print(f'  {s}: {e}')
            continue
        if len(rows) >= 730 * 24 * 0.8:
            data[s] = rows
    if len(data) < 10:
        sys.exit('Data tidak cukup (minimal 10 aset).')
    run(data)


if __name__ == '__main__':
    main()
