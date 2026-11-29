"""Diagnosa Demo: cek sinyal dari signal.json terhadap market Demo Bitget, TANPA mengirim order.

Menampilkan untuk tiap sinyal: ada/tidaknya di market Demo, ukuran order (dan apakah dinaikkan ke
minimum bursa), serta alasan penolakan preflight. Jalankan sebelum uji 14 hari:
    python cek_demo_siap.py
"""
import json

import bitget_orders
import config
import demo_phase7
import uji_demo_unified as unified


def main() -> int:
    print(f"Mode={config.MODE} | modal Demo={config.MODAL_DEMO_USDT} USDT | leverage={config.LEVERAGE}x | "
          f"risk/setup={config.RISK_PER_SETUP_PCT}%")
    notional = config.MODAL_DEMO_USDT * (config.RISK_PER_SETUP_PCT / 100) * config.LEVERAGE
    print(f"Notional per order (sebelum penyesuaian minimum) = {notional:.2f} USDT | "
          f"auto-bump ke min bursa x{config.DEMO_NOTIONAL_MIN_MULT:g}, cap {config.DEMO_NOTIONAL_CAP_PCT:g}% dari modal x leverage")
    try:
        with open("signal.json", encoding="utf-8") as f:
            sinyal = json.load(f).get("signals", [])
    except FileNotFoundError:
        print("signal.json belum ada. Jalankan: python signal_engine.py")
        return 1
    if not sinyal:
        print("Tidak ada sinyal layak di signal.json (itu normal bila pasar tidak memenuhi syarat).")
        return 0

    ex = demo_phase7.build_exchange()
    ex.load_markets()
    print(f"Market Demo termuat: {len(ex.markets)} simbol | sinyal: {len(sinyal)}\n")
    siap = 0
    for s in sinyal:
        sym, arah = str(s.get("symbol") or ""), str(s.get("direction", "")).upper()
        ok_pasar, alasan, sym_ok, _ = unified.demo_tradable_future(ex, sym)
        if not ok_pasar:
            print(f"  X {sym:22} {arah:5} tidak tersedia di Demo ({alasan})")
            continue
        sym = sym_ok or sym
        lv = (s.get("entry_levels") or [None])[0]
        if not lv:
            print(f"  X {sym:22} {arah:5} tanpa level entry")
            continue
        try:
            ok_ukuran, notional_pakai, alasan_ukuran = unified.notional_siap_demo(ex, sym, float(lv["price"]))
            if not ok_ukuran:
                print(f"  X {sym:22} {arah:5} ukuran: {alasan_ukuran}")
                continue
            plan = demo_phase7.preflight(sym, arah, float(lv["price"]), float(lv["sl"]), float(lv["tp"]), notional_pakai)
            siap += 1
            naik = " (dinaikkan ke minimum)" if plan.get("notionalDinaikkanKeMinimum") else ""
            print(f"  OK {sym:22} {arah:5} notional={plan['estimatedNotionalUSDT']:.2f} USDT "
                  f"(min {plan['minimumNotionalUSDT']:.2f}){naik}")
        except bitget_orders.OrderPlanError as e:
            print(f"  X {sym:22} {arah:5} {e}")
        except Exception as e:
            print(f"  X {sym:22} {arah:5} {type(e).__name__}: {e}")
    print(f"\n{siap} dari {len(sinyal)} sinyal lolos preflight Demo (belum ada order yang dikirim).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
