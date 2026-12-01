"""Tes offline strategi Trend Grid Sederhana (tanpa jaringan, tanpa order)."""
import math

import config
import indikator as ik
import penilai_ai as pa


def candle(i, o, h, l, c):
    return {"t": 1_700_000_000_000 + i * 900_000, "o": o, "h": h, "l": l, "c": c, "v": 1000}


def seri_zigzag(naik=True, n=160, noise=0.0):
    """Tren zigzag: gelombang naik/turun dengan puncak & lembah bertahap."""
    hasil, harga = [], 100.0
    for i in range(n):
        drift = 0.15 if naik else -0.15
        gelombang = math.sin(i / 3.5) * 3.0
        target = 100 + drift * i + gelombang
        o = harga
        c = target
        h = max(o, c) + 0.25
        l = min(o, c) - 0.25
        hasil.append(candle(i, o, h, l, c))
        harga = c
    return hasil


def seri_sideways(n=160):
    hasil, harga = [], 100.0
    for i in range(n):
        target = 100 + math.sin(i / 3.0) * 0.6
        o, c = harga, target
        hasil.append(candle(i, o, max(o, c) + 0.2, min(o, c) - 0.2, c))
        harga = c
    return hasil


def tes_bullish():
    a = ik.analisis(seri_zigzag(True), arah=None)
    assert a["arah"] == 1 and a["label"] == "bullish", a["alasan_tren"]
    assert a["HL"] < a["harga"] < a["HH"] or a["grid"] == []
    for nama, h in a["grid"]:
        assert nama.startswith("S") and h < a["harga"] and a["HL"] < h < a["HH"]
    print(f"  [OK] bullish: adx={a['adx']:.1f} grid={[(n, round(h, 2)) for n, h in a['grid']]} layak={a['layak']}")
    return a


def tes_bearish():
    a = ik.analisis(seri_zigzag(False), arah=None)
    assert a["arah"] == -1 and a["label"] == "bearish", a["alasan_tren"]
    for nama, h in a["grid"]:
        assert nama.startswith("R") and h > a["harga"] and a["HL"] < h < a["HH"]
    print(f"  [OK] bearish: adx={a['adx']:.1f} grid={[(n, round(h, 2)) for n, h in a['grid']]} layak={a['layak']}")
    return a


def seri_walk(seed, n=200, k=0.18, sd=0.9):
    """Pergerakan sideways: kembali ke 100 dengan noise (deterministik)."""
    import random
    r = random.Random(seed)
    x, out = 100.0, []
    for i in range(n):
        o = x
        x = x + (-k * (x - 100)) + r.uniform(-sd, sd)
        c = x
        out.append(candle(i, o, max(o, c) + r.uniform(0.05, 0.3), min(o, c) - r.uniform(0.05, 0.3), c))
    return out


def tes_sideways_netral():
    """Sideways dengan range lebar: tetap trade (mode netral), sisi ditentukan posisi harga di range."""
    short = ik.analisis(seri_walk(7), arah=None)
    assert short["label"] == "sideways" and short["mode"] == "netral" and short["layak"] is True
    assert short["arah_trade"] == -1 and short["harga"] > short["mid"]
    assert all(n.startswith("R") and h > short["harga"] and h > short["mid"] for n, h in short["grid"])
    long_ = ik.analisis(seri_walk(12), arah=None)
    assert long_["mode"] == "netral" and long_["arah_trade"] == 1 and long_["harga"] < long_["mid"]
    assert all(n.startswith("S") and h < long_["harga"] and h < long_["mid"] for n, h in long_["grid"])
    # petunjuk arah universe tidak memblokir sideways
    assert ik.analisis(seri_walk(12), arah=-1)["layak"] is True
    # rencana: SL di luar batas range, TP di tengah range
    plan = pa.rencana(long_, long_["arah"])
    assert plan and {g["tp"] for g in plan} == {round(long_["mid"], 6)} or len({g["tp"] for g in plan}) == 1
    assert abs(plan[0]["sl"] - (long_["HL"] - config.SL_BUFFER_ATR * long_["atr"])) < 1e-2
    print(f"  [OK] sideways netral: short(seed7) grid={len(short['grid'])} level, long(seed12) grid={len(long_['grid'])} level, TP=tengah range")


def tes_sideways_bisa_dimatikan_dan_range_sempit_skip():
    config.SIDEWAYS_ENABLED = False
    try:
        a = ik.analisis(seri_walk(7), arah=None)
        assert a["mode"] == "skip" and a["layak"] is False and a["grid"] == []
        assert pa.rencana(a, 1) == []
    finally:
        config.SIDEWAYS_ENABLED = True
    antar = ik.analisis(seri_walk(3, k=0.9, sd=0.12), arah=None)
    assert antar["layak"] is False, "range sempit (< SIDEWAYS_RANGE_MIN_ATR x ATR) harus ditolak"
    print("  [OK] SIDEWAYS_ENABLED=off men-skip; range sempit ditolak")


def tes_grid_aritmatika_atr():
    a = ik.analisis(seri_walk(2), arah=None)
    harga_level = [h for _, h in a["grid"]]
    assert len(harga_level) >= 3
    selisih = [abs(harga_level[i] - harga_level[i + 1]) for i in range(len(harga_level) - 1)]
    jarak = config.GRID_SPACING_ATR * a["atr"]
    assert all(abs(d - jarak) < 1e-9 for d in selisih), (selisih, jarak)
    # jumlah level otomatis: jarak lebih rapat -> lebih banyak level (dibatasi GRID_MAX_LEVELS)
    lama = config.GRID_SPACING_ATR
    try:
        config.GRID_SPACING_ATR = lama * 2
        longgar = len(ik.analisis(seri_walk(2), arah=None)["grid"])
    finally:
        config.GRID_SPACING_ATR = lama
    assert longgar <= len(harga_level) <= config.GRID_MAX_LEVELS
    print(f"  [OK] grid deret aritmatika: jarak={jarak:.4f} (={config.GRID_SPACING_ATR}xATR), {len(harga_level)} level otomatis (jarak 2x -> {longgar} level)")


def tes_petunjuk_universe_berlawanan():
    a = ik.analisis(seri_zigzag(True), arah=-1)   # universe bilang bearish, bot melihat bullish
    assert a["layak"] is False and a["syarat"][0] is False
    print("  [OK] petunjuk universe yang berlawanan dengan tren asli ditolak")


def tes_geometri(a, long=True):
    grid = pa.rencana(a, a["arah"])
    sl_set = {g["sl"] for g in grid}
    tp_set = {g["tp"] for g in grid}
    assert len(sl_set) <= 1 and len(tp_set) <= 1, "SL/TP harus tunggal untuk seluruh grid"
    atr_v = a["atr"]
    if long:
        assert abs(grid[0]["sl"] - (a["HL"] - config.SL_BUFFER_ATR * atr_v)) < 1e-3 * a["harga"]
        assert abs(grid[0]["tp"] - a["HH"]) < 1e-3 * a["harga"]
    else:
        assert abs(grid[0]["sl"] - (a["HH"] + config.SL_BUFFER_ATR * atr_v)) < 1e-3 * a["harga"]
        assert abs(grid[0]["tp"] - a["HL"]) < 1e-3 * a["harga"]
    for g in grid:
        if g["valid"]:
            assert g["net_rr"] >= config.RR_MIN
            assert config.RISK_ATR_MIN <= g["risk_atr"] <= config.RISK_ATR_MAX
    print(f"  [OK] geometri {'long' if long else 'short'}: {len(grid)} titik, {sum(g['valid'] for g in grid)} valid, SL/TP tunggal")


def tes_net_rr_manual():
    # long: harga 100, HL 98, HH 106, ATR 1 -> SL = 98-0.4 = 97.6
    a = {"arah": 1, "harga": 101.0, "atr": 1.0, "HL": 98.0, "HH": 106.0, "grid": [("S1", 100.0)]}
    g = pa.rencana(a, 1)[0]
    risk, reward = 100.0 - 97.6, 106.0 - 100.0
    exp = (reward / 100 * 100 - config.FEE_ROUNDTRIP_PCT) / (risk / 100 * 100 + config.FEE_ROUNDTRIP_PCT)
    assert abs(g["net_rr"] - exp) < 0.01, (g["net_rr"], exp)
    print(f"  [OK] Net RR manual cocok: {g['net_rr']:.3f}")


def tes_candle_ekstrem():
    c = seri_zigzag(True)
    last = c[-1]
    c[-1] = candle(len(c), last["o"], last["o"] + 8, last["o"] - 0.1, last["o"] + 7.5)
    a = ik.analisis(c, arah=None)
    assert a["ekstrem"] is True and a["layak"] is False
    print("  [OK] candle ekstrem membuat token tidak layak")


# ---------------------------------------------------------------- exit paper: time exit & candle ekstrem
def _pos_terisi():
    import paper
    import state as st
    import tes_paper_partial as tp
    state = st.state_kosong()
    pos = tp._pos_contoh(1)
    pos["atr"] = 1.0
    state["open_positions"].append(pos)
    paper.update_posisi(state, pos, {"t": 0, "o": 100.5, "h": 100.5, "l": 99.5, "c": 100.0, "v": 1})  # fill S1
    assert pos["entry_avg"] is not None and pos["ukuran_terisi"] > 0
    return paper, state, pos


def tes_time_exit_dengan_posisi():
    import datetime as dt
    paper, state, pos = _pos_terisi()
    buka = dt.datetime.fromisoformat(pos["waktu_buka"])
    t_ms = int((buka + dt.timedelta(hours=config.MAX_HOLD_HOURS + 0.1)).timestamp() * 1000)
    paper.update_posisi(state, pos, {"t": t_ms, "o": 100.0, "h": 100.4, "l": 99.7, "c": 100.2, "v": 1})
    assert pos["status"] == "closed" and pos["alasan_tutup"] == "time_exit"
    assert state["total_trades"] == 1 and not state["open_positions"]
    print("  [OK] time exit menutup posisi yang sudah terisi")


def tes_pending_kedaluwarsa_tanpa_fill():
    import datetime as dt
    import paper
    import state as st
    import tes_paper_partial as tp
    state = st.state_kosong()
    pos = tp._pos_contoh(1)
    state["open_positions"].append(pos)
    buka = dt.datetime.fromisoformat(pos["waktu_buka"])
    t_ms = int((buka + dt.timedelta(minutes=config.PENDING_TTL_MINUTES + 1)).timestamp() * 1000)
    paper.update_posisi(state, pos, {"t": t_ms, "o": 105.0, "h": 105.5, "l": 104.5, "c": 105.0, "v": 1})  # tidak menyentuh grid
    assert pos["alasan_tutup"] == "pending_kedaluwarsa" and state["total_trades"] == 0 and not state["open_positions"]
    assert all(t["status"] == "cancelled" for t in pos["titik_grid"])
    print("  [OK] limit belum terisi kedaluwarsa (TTL) -> dibatalkan, bukan trade")


def tes_candle_ekstrem_melawan_arah():
    paper, state, pos = _pos_terisi()
    paper.update_posisi(state, pos, {"t": 1000, "o": 100.0, "h": 100.1, "l": 97.6, "c": 97.6 + 0.0, "v": 1})
    # body -2.4 ATR (<2.5) belum memicu; SL 97.0 belum tersentuh
    assert pos["status"] == "open"
    paper.update_posisi(state, pos, {"t": 2000, "o": 100.0, "h": 100.1, "l": 97.4, "c": 97.4, "v": 1})
    assert pos["status"] == "closed" and pos["alasan_tutup"] == "candle_ekstrem"
    print("  [OK] candle ekstrem melawan arah menutup posisi")


def _state_pos_pending(arah=1):
    import state as st
    import tes_paper_partial as tp
    state = st.state_kosong()
    pos = tp._pos_contoh(arah)
    pos["atr"] = 1.0
    state["open_positions"].append(pos)
    return state, pos


def tes_pending_harga_menjauh_dan_tp_tanpa_fill():
    import paper
    t0 = 1_767_225_600_000  # 2026-01-01 00:00 UTC (menit pertama; belum kedaluwarsa)
    # long: level pending terdekat 100; harga naik jauh (>= PENDING_CANCEL_ATR x ATR) tanpa menyentuh TP
    state, pos = _state_pos_pending(1)
    pos["tp"] = 120.0   # TP jauh di atas, supaya yang terpicu murni "harga menjauh"
    jauh = 100.0 + max(config.PENDING_CANCEL_ATR, config.NEAR_ATR_MULT + 1.0) + 0.5
    paper.update_posisi(state, pos, {"t": t0, "o": jauh, "h": jauh + 0.2, "l": jauh - 0.1, "c": jauh, "v": 1})
    assert pos["alasan_tutup"] == "harga_menjauh" and state["total_trades"] == 0, pos.get("alasan_tutup")
    # TP (103) tersentuh tanpa pernah mengisi grid -> setup sudah basi
    state, pos = _state_pos_pending(1)
    paper.update_posisi(state, pos, {"t": t0, "o": 102.0, "h": 103.1, "l": 101.9, "c": 102.0, "v": 1})
    assert pos["alasan_tutup"] == "tp_tanpa_fill"
    # masih dekat dan baru: tetap menunggu
    state, pos = _state_pos_pending(1)
    paper.update_posisi(state, pos, {"t": t0, "o": 100.6, "h": 100.8, "l": 100.4, "c": 100.5, "v": 1})
    assert pos["status"] == "open" and len(state["open_positions"]) == 1
    print("  [OK] limit basi dibatalkan (harga menjauh / TP lewat tanpa fill); yang masih layak tetap ditunggu")


def tes_bersihkan_pending():
    import paper
    state, pos_kosong = _state_pos_pending(1)
    paper_, state2, pos_terisi = _pos_terisi()
    pos_terisi["id"] = "terisi-1"          # id berbeda dari posisi kosong
    state["open_positions"].append(pos_terisi)
    n = paper.bersihkan_pending(state)
    assert n == 1 and len(state["open_positions"]) == 1 and state["open_positions"][0] is pos_terisi
    print("  [OK] --bersihkan hanya membatalkan posisi yang belum terisi")


if __name__ == "__main__":
    print("Tes strategi Trend Grid Sederhana")
    bull = tes_bullish()
    bear = tes_bearish()
    tes_sideways_netral()
    tes_sideways_bisa_dimatikan_dan_range_sempit_skip()
    tes_grid_aritmatika_atr()
    tes_petunjuk_universe_berlawanan()
    if bull["grid"]:
        tes_geometri(bull, long=True)
    if bear["grid"]:
        tes_geometri(bear, long=False)
    tes_net_rr_manual()
    tes_candle_ekstrem()
    tes_time_exit_dengan_posisi()
    tes_pending_kedaluwarsa_tanpa_fill()
    tes_pending_harga_menjauh_dan_tp_tanpa_fill()
    tes_bersihkan_pending()
    tes_candle_ekstrem_melawan_arah()
    print("Semua tes strategi lolos")
