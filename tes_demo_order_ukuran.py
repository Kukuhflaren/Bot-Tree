"""Tes offline: ukuran order Demo (minimum bursa) dan ambang pembatalan paper."""
from decimal import Decimal

import bitget_orders
import config
import demo_phase7 as d


class BursaPalsu:
    """amount_to_precision memotong ke kelipatan `step` (seperti presisi kontrak Bitget)."""
    def __init__(self, step):
        self.step = Decimal(str(step))

    def amount_to_precision(self, sym, jumlah):
        q = (Decimal(str(jumlah)) / self.step).to_integral_value(rounding="ROUND_FLOOR") * self.step
        return str(q)


MARKET = {"contractSize": 1}


def tes_pembulatan_di_bawah_minimum_dinaikkan():
    # Kasus log: NVDA, notional diminta 6 USDT (min 5 x 1.2), step 0.05 kontrak @200 -> 10 USDT per langkah
    ex = BursaPalsu("0.01")
    kontrak, nilai, naik = d.ukur_order(ex, "NVDA", MARKET, 200.0, 4.0, Decimal("5"))
    assert naik is True and nilai >= Decimal("5"), (kontrak, nilai)
    print(f"  [OK] 4 USDT < min 5 USDT -> dinaikkan menjadi {nilai} USDT ({kontrak} kontrak)")


def tes_cukup_tidak_diubah():
    ex = BursaPalsu("0.001")
    kontrak, nilai, naik = d.ukur_order(ex, "X", MARKET, 10.0, 6.0, Decimal("5"))
    assert naik is False and nilai >= 5
    print("  [OK] order yang sudah >= minimum tidak diubah")


def tes_hard_cap_menolak_minimum_besar():
    # BTC: step 0.001 x harga 59000 = 59 USDT per langkah; cap = modal x leverage x CAP_PCT
    import risk
    ex = BursaPalsu("0.001")
    cap = risk.hard_cap_notional(float(config.MODAL_DEMO_USDT))
    harga = (cap / 0.001) * 3          # satu langkah kontrak = 3x cap
    try:
        d.ukur_order(ex, "BTC", MARKET, harga, 4.0, Decimal("5"))
    except bitget_orders.OrderPlanError as e:
        assert "hard cap" in str(e), e
        print("  [OK] minimum yang melewati hard cap ditolak (pengaman modal)")
        return
    raise AssertionError("seharusnya ditolak")


def tes_kebijakan_auto_bump_risk():
    import risk
    a = risk.adjust_notional_for_exchange_min(4.0, 5.0, modal_usdt=40.0)
    assert a["ok"] and a["bumped"] and abs(a["adjusted"] - 5.0 * config.DEMO_NOTIONAL_MIN_MULT) < 1e-9
    b = risk.adjust_notional_for_exchange_min(4.0, 5000.0, modal_usdt=40.0)
    assert b["ok"] is False and "hard cap" in b["reason"]
    print("  [OK] risk.adjust_notional_for_exchange_min: bump x min_mult, tolak di atas hard cap")


def tes_ambang_batal_paper_di_luar_jangkauan_grid():
    import paper
    atr = 1.0
    level_terjauh = 100.0
    # grid dibuat sampai NEAR_ATR_MULT x ATR dari harga; tepat setelah dibuat tidak boleh langsung batal
    harga = level_terjauh + config.NEAR_ATR_MULT * atr
    pos = {"arah": 1, "atr": atr, "tp": 150.0, "waktu_buka": "2026-01-01T00:00:00+00:00",
           "titik_grid": [{"harga": level_terjauh, "status": "pending"}], "entry_avg": None, "ukuran_terisi": 0.0}
    candle = {"t": 1_767_225_600_000, "o": harga, "h": harga + 0.1, "l": harga - 0.1, "c": harga, "v": 1}
    assert paper._alasan_pending_basi(pos, candle) is None
    batas = max(config.PENDING_CANCEL_ATR, config.NEAR_ATR_MULT + 1.0)
    candle["c"] = level_terjauh + batas * atr + 0.01
    candle["h"] = candle["c"] + 0.1
    assert paper._alasan_pending_basi(pos, candle) == "harga_menjauh"
    print("  [OK] limit baru dibuat tidak langsung dibatalkan; batal hanya bila menjauh melewati ambang (>= NEAR+1 ATR)")


def tes_order_book_selisih_jam():
    import time
    import trade_costs as tc
    now = 1_800_000_000_000
    book = {"bids": [[100.0, 1000]], "asks": [[100.1, 1000]], "timestamp": now + 600}  # 0,6 dtk di depan jam lokal
    args = (book, 10.0, 1.0, now, 3.0, 1.0)
    try:
        tc.order_book_metrics(*args)                      # perilaku lama: ditolak
        raise AssertionError("tanpa toleransi harus ditolak")
    except ValueError as e:
        assert "future" in str(e)
    assert tc.order_book_metrics(*args, future_tolerance_seconds=2.0)["spread_bps"] > 0
    book["timestamp"] = now + 9000                        # terlalu jauh di depan -> tetap ditolak
    try:
        tc.order_book_metrics(book, 10.0, 1.0, now, 3.0, 1.0, future_tolerance_seconds=2.0)
        raise AssertionError("harus ditolak")
    except ValueError:
        pass
    book["timestamp"] = now - 5000                        # basi tetap ditolak
    try:
        tc.order_book_metrics(book, 10.0, 1.0, now, 3.0, 1.0, future_tolerance_seconds=2.0)
        raise AssertionError("harus ditolak")
    except ValueError as e:
        assert "stale" in str(e)

    class Bursa:
        def fetch_time(self):
            return time.time() * 1000 + 1500              # jam server 1,5 dtk di depan jam lokal
    off = d.selisih_jam_server_ms(Bursa())
    assert 1200 < off < 1800, off
    class BursaRusak:
        def fetch_time(self):
            raise RuntimeError("jaringan")
    assert d.selisih_jam_server_ms(BursaRusak()) == 0
    print("  [OK] order book: toleransi selisih jam + jam server dipakai; yang terlalu jauh/basi tetap ditolak")


if __name__ == "__main__":
    print("Tes ukuran order Demo & ambang batal paper")
    tes_pembulatan_di_bawah_minimum_dinaikkan()
    tes_cukup_tidak_diubah()
    tes_hard_cap_menolak_minimum_besar()
    tes_kebijakan_auto_bump_risk()
    tes_order_book_selisih_jam()
    tes_ambang_batal_paper_di_luar_jangkauan_grid()
    print("Semua tes lolos")
