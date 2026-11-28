"""Strategi Trend Grid Sederhana. Semua parameter dibaca dari .env lewat config.py.

Klasifikasi:
  - Bullish : struktur HH+HL + EMA cepat > EMA lambat + ADX >= ADX_TREND_MIN  -> Long grid
  - Bearish : struktur LH+LL + EMA cepat < EMA lambat + ADX >= ADX_TREND_MIN  -> Short grid
  - Sideways: tidak ada tren dan ADX < ADX_SIDEWAYS_MAX -> mode NETRAL (range trade)
              jika range cukup lebar (>= SIDEWAYS_RANGE_MIN_ATR x ATR); selain itu skip.
  - Campur  : tidak ada tren tetapi ADX tinggi / sinyal bertentangan -> skip.

Grid = deret aritmatika otomatis berbasis ATR:
  jarak   = GRID_SPACING_ATR x ATR
  Long  : level_k = HL + (k + 0.5) x jarak      (di bawah harga; k = 0, 1, 2, ...)
  Short : level_k = HH - (k + 0.5) x jarak      (di atas harga)
  Jumlah level otomatis (maks GRID_MAX_LEVELS, dalam NEAR_ATR_MULT x ATR dari harga).
  SL tunggal = HL - SL_BUFFER_ATR x ATR (long) / HH + SL_BUFFER_ATR x ATR (short).
  TP tren = HH (long) / HL (short). TP sideways = tengah range atau sisi berlawanan (SIDEWAYS_TP).
"""
from __future__ import annotations

import config

TREN_W = int(getattr(config, "STRUCT_PIVOT_W", 4))  # jendela pivot struktur puncak/lembah (dari .env)


# ---------------------------------------------------------------- indikator dasar
def ema(nilai, n):
    k = 2 / (n + 1)
    e = nilai[0]
    hasil = []
    for x in nilai:
        e = x * k + e * (1 - k)
        hasil.append(e)
    return hasil


def rsi_seri(closes, n=14):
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


def atr(c, n=14):
    tr = []
    for i in range(1, len(c)):
        tr.append(max(
            c[i]["h"] - c[i]["l"],
            abs(c[i]["h"] - c[i - 1]["c"]),
            abs(c[i]["l"] - c[i - 1]["c"]),
        ))
    if len(tr) < n:
        return sum(tr) / len(tr) if tr else 0.0
    return sum(tr[-n:]) / n


def pivot(c, w=3):
    """Daftar nilai puncak dan lembah (tanpa indeks). Dipertahankan untuk kompatibilitas."""
    ph, pl = [], []
    for i in range(w, len(c) - w):
        H = L = True
        for j in range(1, w + 1):
            if c[i]["h"] <= c[i - j]["h"] or c[i]["h"] <= c[i + j]["h"]:
                H = False
            if c[i]["l"] >= c[i - j]["l"] or c[i]["l"] >= c[i + j]["l"]:
                L = False
        if H:
            ph.append(c[i]["h"])
        if L:
            pl.append(c[i]["l"])
    return ph, pl


def swing(c, w=TREN_W):
    """Puncak dan lembah beserta indeks: ([(idx, harga)], [(idx, harga)])."""
    ph, pl = [], []
    for i in range(w, len(c) - w):
        H = L = True
        for j in range(1, w + 1):
            # kiri boleh sama (>=), kanan harus lebih rendah (>): puncak kembar -> ambil yang terakhir
            if c[i]["h"] < c[i - j]["h"] or c[i]["h"] <= c[i + j]["h"]:
                H = False
            if c[i]["l"] > c[i - j]["l"] or c[i]["l"] >= c[i + j]["l"]:
                L = False
        if H:
            ph.append((i, c[i]["h"]))
        if L:
            pl.append((i, c[i]["l"]))
    return ph, pl


def adx(c, n=14):
    """Average Directional Index (Wilder). Nilai ADX terakhir (0-100)."""
    if len(c) < n + 2:
        return 0.0
    plus_dm, minus_dm, tr_list = [], [], []
    for i in range(1, len(c)):
        up = c[i]["h"] - c[i - 1]["h"]
        down = c[i - 1]["l"] - c[i]["l"]
        plus_dm.append(up if up > down and up > 0 else 0.0)
        minus_dm.append(down if down > up and down > 0 else 0.0)
        tr_list.append(max(
            c[i]["h"] - c[i]["l"],
            abs(c[i]["h"] - c[i - 1]["c"]),
            abs(c[i]["l"] - c[i - 1]["c"]),
        ))

    def wilder_smooth(data, period):
        if len(data) < period:
            return []
        out = [sum(data[:period])]
        for i in range(period, len(data)):
            out.append(out[-1] - (out[-1] / period) + data[i])
        return out

    atr_s = wilder_smooth(tr_list, n)
    plus_s = wilder_smooth(plus_dm, n)
    minus_s = wilder_smooth(minus_dm, n)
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


def klaster(level, toleransi):
    hasil, grup = [], []
    for x in sorted(level):
        if grup and x - grup[-1] > toleransi:
            hasil.append(sum(grup) / len(grup))
            grup = []
        grup.append(x)
    if grup:
        hasil.append(sum(grup) / len(grup))
    return hasil


# ---------------------------------------------------------------- klasifikasi tren
def klasifikasi_tren(c):
    """arah: 1=bullish, -1=bearish, 0=bukan tren (sideways atau campur)."""
    kosong = {
        "arah": 0, "label": "campur", "adx": 0.0, "struktur": 0, "ema_bias": 0,
        "puncak": [], "lembah": [], "alasan": "data kurang",
    }
    if len(c) < 40:
        return kosong

    cl = [x["c"] for x in c]
    e_cepat, e_lambat = ema(cl, int(config.EMA_FAST)), ema(cl, int(config.EMA_SLOW))
    adx_val = adx(c, int(config.ADX_PERIOD))
    adx_min = float(config.ADX_TREND_MIN)
    adx_side = float(config.ADX_SIDEWAYS_MAX)

    ph, pl = swing(c, TREN_W)
    struktur = 0
    if len(ph) >= 2 and len(pl) >= 2:
        if ph[-1][1] > ph[-2][1] and pl[-1][1] > pl[-2][1]:
            struktur = 1   # HH + HL
        elif ph[-1][1] < ph[-2][1] and pl[-1][1] < pl[-2][1]:
            struktur = -1  # LH + LL
    ema_bias = 1 if e_cepat[-1] > e_lambat[-1] else (-1 if e_cepat[-1] < e_lambat[-1] else 0)

    arah, alasan = 0, []
    if struktur == 0:
        alasan.append("struktur campur")
    if struktur != 0 and ema_bias != struktur:
        alasan.append("EMA berlawanan struktur")
    if adx_val < adx_min:
        alasan.append(f"ADX {adx_val:.1f} < {adx_min:g}")
    if struktur != 0 and ema_bias == struktur and adx_val >= adx_min:
        arah = struktur

    if arah > 0:
        label = "bullish"
    elif arah < 0:
        label = "bearish"
    elif adx_val < adx_side:
        label = "sideways"
    else:
        label = "campur"

    return {
        "arah": arah, "label": label, "adx": adx_val,
        "struktur": struktur, "ema_bias": ema_bias,
        "puncak": ph[-2:], "lembah": pl[-2:],
        "alasan": ", ".join(alasan) or "ok",
    }


# ---------------------------------------------------------------- HL / HH dan grid
def batas_range(c, arah, ph, pl):
    """(HL, HH) untuk arah tren. HL = dasar grid, HH = puncak grid."""
    if arah > 0:
        i_hl, hl = pl[-1]
        hh = max(ph[-1][1], max(x["h"] for x in c[i_hl:]))
        return hl, hh
    i_hh, hh = ph[-1]
    hl = min(pl[-1][1], min(x["l"] for x in c[i_hh:]))
    return hl, hh


def batas_range_sideways(c, ph, pl):
    """(HL, HH) range sideways dari swing dalam SIDEWAYS_LOOKBACK candle terakhir.
    None bila puncak/lembah yang menyentuh batas range kurang dari SIDEWAYS_MIN_SWINGS."""
    awal = max(0, len(c) - int(config.SIDEWAYS_LOOKBACK))
    ph_w = [p for i, p in ph if i >= awal]
    pl_w = [p for i, p in pl if i >= awal]
    n_min = int(config.SIDEWAYS_MIN_SWINGS)
    if len(ph_w) < n_min or len(pl_w) < n_min:
        return None
    return min(pl_w), max(ph_w)


def bangun_grid(arah, harga, hl, hh, atr_val, batas_atas=None, batas_bawah=None):
    """Grid deret aritmatika otomatis: jarak = GRID_SPACING_ATR x ATR.

    arah 1 : level_k = HL + (k+0.5) x jarak, hanya di bawah harga (dan di bawah batas_atas bila ada).
    arah -1: level_k = HH - (k+0.5) x jarak, hanya di atas harga (dan di atas batas_bawah bila ada).
    Jumlah level mengikuti lebar range dan jarak ATR; GRID_MAX_LEVELS hanya batas pengaman.
    Return list (nama, harga); S1/R1 = level terdekat dengan harga.
    """
    if arah == 0 or atr_val <= 0 or hh <= hl:
        return []
    jarak = float(config.GRID_SPACING_ATR) * atr_val
    if jarak <= 0:
        return []
    near = float(config.NEAR_ATR_MULT) * atr_val
    maks = int(config.GRID_MAX_LEVELS)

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
        prefix = "S"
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
        prefix = "R"
    level = level[:maks]
    return [(f"{prefix}{i + 1}", h) for i, h in enumerate(level)]


# ---------------------------------------------------------------- analisis utama
def analisis(c, arah=None, near_pct=None, score_min=None, near_mode=None,
             near_atr_mult=None, c30=None):
    """Analisis satu token. Parameter selain `c` dan `arah` dipertahankan agar pemanggil
    lama tetap jalan; strategi memakai nilai dari config (.env).

    arah: None = deteksi otomatis. 1/-1 = petunjuk dari universe: bila deteksi menunjukkan
    tren yang berlawanan, token tidak layak. Bila deteksi = sideways, petunjuk diabaikan.

    Hasil penting: "arah" (1/-1/0), "mode" (tren/netral/skip), "arah_trade" (1 long, -1 short,
    0 tidak trade). Pada mode netral arah_trade ditentukan posisi harga terhadap tengah range.
    """
    score_min = float(config.SCORE_MIN if score_min is None else score_min)
    tren = klasifikasi_tren(c)
    arah_det = tren["arah"]
    label = tren["label"]
    harga = c[-1]["c"] if c else 0.0
    atr_val = atr(c, int(config.ATR_PERIOD)) if c else 0.0
    adx_val = tren["adx"]
    ts = c[-1]["t"] if c else None

    ph = pl = []
    if len(c) >= 40:
        ph, pl = swing(c, TREN_W)

    mode, arah_trade = "skip", 0
    hl = hh = mid = None
    grid = []
    range_min = float(config.RANGE_MIN_ATR)

    if arah_det != 0 and ph and pl:
        mode, arah_trade = "tren", arah_det
        hl, hh = batas_range(c, arah_det, ph, pl)
        mid = (hl + hh) / 2
        grid = bangun_grid(arah_det, harga, hl, hh, atr_val)
    elif label == "sideways" and bool(config.SIDEWAYS_ENABLED) and ph and pl:
        batas = batas_range_sideways(c, ph, pl)
        range_min = float(config.SIDEWAYS_RANGE_MIN_ATR)
        if batas is not None:
            hl, hh = batas
            mid = (hl + hh) / 2
            if hl < harga < hh:
                mode = "netral"
                arah_trade = 1 if harga < mid else -1
                if arah_trade > 0:
                    grid = bangun_grid(1, harga, hl, hh, atr_val, batas_atas=mid)
                else:
                    grid = bangun_grid(-1, harga, hl, hh, atr_val, batas_bawah=mid)

    range_atr = ((hh - hl) / atr_val) if (hh is not None and atr_val > 0) else 0.0

    # candle ekstrem: body candle terakhir terlalu besar (relatif ATR)
    ekstrem = False
    if c and atr_val > 0:
        body = abs(c[-1]["c"] - c[-1]["o"])
        ekstrem = body > float(config.EXTREME_BODY_ATR) * atr_val

    if mode == "tren":
        cocok_petunjuk = arah in (None, 0) or arah == arah_det
        adx_ok = adx_val >= float(config.ADX_TREND_MIN)
    elif mode == "netral":
        cocok_petunjuk = True      # petunjuk arah universe tidak relevan di range
        adx_ok = adx_val < float(config.ADX_SIDEWAYS_MAX)
    else:
        cocok_petunjuk, adx_ok = False, False

    jarak_atr = None
    if grid and atr_val > 0:
        jarak_atr = min(abs(harga - h) for _, h in grid) / atr_val

    syarat = [
        mode in ("tren", "netral") and cocok_petunjuk,   # trend_or_range
        adx_ok,                                           # adx_ok
        range_atr >= range_min,                           # range_ok
        False,                                            # minimum_score (diisi di bawah)
        bool(grid),                                       # grid_available
    ]

    near_max = max(float(config.NEAR_ATR_MULT), 0.1)
    s_tren = 30 if syarat[0] else 0
    s_adx = (15 + min(10.0, max(0.0, adx_val - float(config.ADX_TREND_MIN)))) if (syarat[1] and mode == "tren") else (15 if syarat[1] else 0)
    s_dekat = 20 * max(0.0, 1 - jarak_atr / near_max) if (grid and jarak_atr is not None) else 0
    s_range = 15 if syarat[2] else 0
    s_tenang = 0 if ekstrem else 10
    rincian = [(n, round(v, 1)) for n, v in (("tren", s_tren), ("adx", s_adx), ("dekat_grid", s_dekat),
                                            ("range", s_range), ("tanpa_ekstrem", s_tenang))]
    mentah = int(round(s_tren + s_adx + s_dekat + s_range + s_tenang))
    syarat[3] = mentah >= score_min
    layak = all(syarat) and not ekstrem

    if not grid:
        zona = "tanpa_grid"
    elif jarak_atr is not None and jarak_atr <= 1.0:
        zona = "dekat_grid"
    else:
        zona = "dalam_jangkauan"

    cl = [x["c"] for x in c]
    rsi_all = rsi_seri(cl) if len(cl) > 15 else []
    rsi_val = rsi_all[-1] if rsi_all else None

    return {
        "arah": arah_det,
        "mode": mode,
        "arah_trade": arah_trade,
        "label": label,
        "harga": harga,
        "atr": atr_val,
        "adx": adx_val,
        "HL": hl,
        "HH": hh,
        "mid": mid,
        "range_atr": range_atr,
        "grid": grid,
        "syarat": syarat,
        "layak": layak,
        "ekstrem": ekstrem,
        "mentah": mentah,
        "skor": mentah,
        "zona": zona,
        "rincian": rincian,
        "rsi": rsi_val,
        "candle_timestamp": ts,
        "jarak_atr": jarak_atr,
        "jarak_sr": (min(abs(harga - h) for _, h in grid) / harga * 100) if (grid and harga) else 0.0,
        "dasar": [tren["struktur"] != 0, tren["ema_bias"] != 0 and tren["ema_bias"] == tren["struktur"], adx_val >= float(config.ADX_TREND_MIN)],
        "layak_persen": bool(layak),
        "layak_atr": bool(layak),
        "tren_info": {
            "tren": tren["struktur"],
            "puncak": [p for _, p in tren["puncak"]],
            "lembah": [p for _, p in tren["lembah"]],
        },
        "alasan_tren": tren["alasan"],
    }
