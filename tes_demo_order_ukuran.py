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


def tes_order_di_bawah_minimum_dinaikkan():
    # Kasus log: NVDA, notional diminta 4 USDT, minimum 5 USDT, step 0.01 kontrak
    ex = BursaPalsu("0.01")
    kontrak, nilai, naik = d.ukur_order(ex, "NVDA", MARKET, 200.0, 4.0, Decimal("5"))
    assert naik is True and nilai >= Decimal("5"), (kontrak, nilai)
    assert nilai / Decimal(str(config.LEVERAGE)) <= Decimal(str(config.MODAL_DEMO_USDT * config.DEMO_MAX_MARGIN_PCT / 100))
    print(f"  [OK] 4 USDT < min 5 USDT -> dinaikkan menjadi {nilai} USDT ({kontrak} kontrak)")


def tes_cukup_tidak_diubah():
    ex = BursaPalsu("0.001")
    kontrak, nilai, naik = d.ukur_order(ex, "X", MARKET, 10.0, 6.0, Decimal("5"))
    assert naik is False and nilai >= 5
    print("  [OK] order yang sudah >= minimum tidak diubah")


def tes_batas_margin_menolak_minimum_besar():
    # BTC: step 0.001 x harga 59000 = 59 USDT per langkah -> margin 14.7 USDT > 10% x 40 = 4
    ex = BursaPalsu("0.001")
    try:
        d.ukur_order(ex, "BTC", MARKET, 59000.0, 4.0, Decimal("5"))
    except bitget_orders.OrderPlanError as e:
        assert "melebihi batas" in str(e)
        print("  [OK] minimum yang butuh margin terlalu besar ditolak (pengaman modal)")
        return
    raise AssertionError("seharusnya ditolak")


def tes_bump_dimatikan():
    config.DEMO_BUMP_TO_MIN_NOTIONAL = False
    try:
        d.ukur_order(BursaPalsu("0.01"), "NVDA", MARKET, 200.0, 4.0, Decimal("5"))
    except bitget_orders.OrderPlanError as e:
        assert "below minimum" in str(e)
        print("  [OK] DEMO_BUMP_TO_MIN_NOTIONAL=off -> perilaku lama (ditolak)")
        return
    finally:
        config.DEMO_BUMP_TO_MIN_NOTIONAL = True
    raise AssertionError("seharusnya ditolak")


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


if __name__ == "__main__":
    print("Tes ukuran order Demo & ambang batal paper")
    tes_order_di_bawah_minimum_dinaikkan()
    tes_cukup_tidak_diubah()
    tes_batas_margin_menolak_minimum_besar()
    tes_bump_dimatikan()
    tes_ambang_batal_paper_di_luar_jangkauan_grid()
    print("Semua tes lolos")
