#!/usr/bin/env python3
"""Terapkan perbaikan Demo ke uji_demo_unified.py."""
from pathlib import Path
import sys

p = Path("uji_demo_unified.py")
if not p.exists():
    sys.exit("uji_demo_unified.py tidak ditemukan")
t = p.read_text(encoding="utf-8")
if "demo_tradable_future" in t and "notional_siap_demo" in t:
    print("Sudah ter-patch.")
    raise SystemExit(0)
if t.strip() == "PLACEHOLDER" or (len(t) < 200 and "PLACEHOLDER" in t):
    sys.exit(
        "uji rusak (PLACEHOLDER). Pulihkan:\n"
        "  git fetch origin && git show origin/main~8:uji_demo_unified.py > uji_demo_unified.py\n"
        "  python apply_demo_fix.py"
    )

if "import bitget_orders" not in t:
    if "import demo_phase7\n" not in t:
        sys.exit("pola import tidak ditemukan")
    t = t.replace("import demo_phase7\n", "import bitget_orders\nimport demo_phase7\n", 1)

old_ai = """    if pakai_ai:
        ok, output = run_command("ai_kelayakan.py", ["--pakai-ai"])
        print(f"Pipeline AI kelayakan (opsional): {'OK' if ok else 'dilewati'}")
        if output:
            print(output[-1200:])
    return True
"""
new_ai = """    if not pakai_ai:
        print("Pipeline AI kelayakan: dilewati (USE_AI=off / tanpa --pakai-ai)")
        return True
    try:
        ok, output = run_command("ai_kelayakan.py", ["--pakai-ai"])
        print(f"Pipeline AI kelayakan (opsional): {'OK' if ok else 'dilewati (error non-fatal)'}")
        if output:
            print(output[-1200:])
    except Exception as exc:
        print(f"Pipeline AI kelayakan: dilewati (exception non-fatal: {type(exc).__name__}: {exc})")
    return True
"""
if old_ai not in t:
    sys.exit("blok AI tidak cocok dengan file ini")
t = t.replace(old_ai, new_ai, 1)

old_loop = """                            for signal in signals:
                                direction = str(signal.get("direction", "")).upper()
                                levels = signal.get("entry_levels") or []
                                if not levels:
                                    continue
                                if signal.get("symbol") not in exchange.markets:
                                    print(f"  Lewati {signal.get('symbol')}: tidak ada di market Demo Bitget.")
                                    continue
                                level = levels[0]
                                trade_id = None
                                try:
                                    all_positions = active_positions(exchange, [])
                                    all_orders = open_orders(exchange)
                                    if all_positions or all_orders:
                                        print("Ada posisi/order exchange; entry baru ditahan sampai rekonsiliasi selesai.")
                                        break
                                    risk_ok, risk_reason = risk.boleh_order_baru(
                                        demo_risk_state(DEMO_JOURNAL, all_positions)
                                    )
                                    if not risk_ok:
                                        print(f"Risk gate: entry Demo ditahan — {risk_reason}")
                                        break
                                    plan = demo_phase7.preflight(
                                        signal["symbol"], direction,
                                        float(level["price"]), float(level["sl"]),
                                        float(level["tp"]), float(risk_notional()),
                                    )
"""
new_loop = """                            for signal in signals:
                                direction = str(signal.get("direction", "")).upper()
                                levels = signal.get("entry_levels") or []
                                if not levels:
                                    continue
                                raw_symbol = str(signal.get("symbol") or "")
                                tradable, why, resolved_symbol, _market = demo_tradable_future(
                                    exchange, raw_symbol
                                )
                                if not tradable:
                                    print(
                                        f"  Lewati {raw_symbol}: bukan future/swap Demo "
                                        f"atau tidak ada di exchange.markets ({why})."
                                    )
                                    continue
                                level = levels[0]
                                trade_id = None
                                try:
                                    all_positions = active_positions(exchange, [])
                                    all_orders = open_orders(exchange)
                                    if all_positions or all_orders:
                                        print("Ada posisi/order exchange; entry baru ditahan sampai rekonsiliasi selesai.")
                                        break
                                    risk_ok, risk_reason = risk.boleh_order_baru(
                                        demo_risk_state(DEMO_JOURNAL, all_positions)
                                    )
                                    if not risk_ok:
                                        print(f"Risk gate: entry Demo ditahan — {risk_reason}")
                                        break
                                    size_ok, notional_use, size_reason = notional_siap_demo(
                                        exchange,
                                        resolved_symbol or raw_symbol,
                                        float(level["price"]),
                                    )
                                    if not size_ok:
                                        print(
                                            f"  Lewati {resolved_symbol or raw_symbol}: "
                                            f"notional tidak memenuhi min/cap — {size_reason}"
                                        )
                                        continue
                                    plan = demo_phase7.preflight(
                                        resolved_symbol or raw_symbol, direction,
                                        float(level["price"]), float(level["sl"]),
                                        float(level["tp"]), float(notional_use),
                                    )
"""
if old_loop not in t:
    sys.exit("blok loop order tidak cocok")
t = t.replace(old_loop, new_loop, 1)

old_end = """def risk_notional() -> float:
    return config.MODAL_DEMO_USDT * (config.RISK_PER_SETUP_PCT / 100) * config.LEVERAGE


if __name__ == "__main__":
    raise SystemExit(main())
"""
new_end = """def risk_notional() -> float:
    return config.MODAL_DEMO_USDT * (config.RISK_PER_SETUP_PCT / 100) * config.LEVERAGE


def demo_tradable_future(exchange, symbol: str):
    resolved, market, why = bitget_orders.resolve_symbol_market(exchange, symbol)
    if market is None:
        return False, why, None, None
    ok, detail = bitget_orders.is_swap_future_market(market)
    if not ok:
        return False, f"{resolved}: {detail}", resolved, market
    return True, "ok", resolved, market


def notional_siap_demo(exchange, symbol: str, entry_price: float):
    resolved, market, why = bitget_orders.resolve_symbol_market(exchange, symbol)
    if market is None:
        return False, 0.0, why
    min_n = bitget_orders.market_min_notional(market, entry_price)
    min_f = float(min_n) if min_n is not None else None
    adj = risk.adjust_notional_for_exchange_min(
        risk_notional(), min_f, modal_usdt=float(config.MODAL_DEMO_USDT),
    )
    if adj["bumped"]:
        print(
            f"  Notional auto-bump {symbol}: {adj['requested']:.4f} → {adj['adjusted']:.4f} USDT "
            f"(min bursa {adj['min_notional']:.4f} × {adj['min_mult']}, cap {adj['hard_cap']:.4f})"
        )
    if not adj["ok"]:
        return False, float(adj["adjusted"]), adj["reason"]
    return True, float(adj["adjusted"]), adj["reason"]


if __name__ == "__main__":
    raise SystemExit(main())
"""
if old_end not in t:
    sys.exit("blok risk_notional tidak cocok")
t = t.replace(old_end, new_end, 1)
p.write_text(t, encoding="utf-8")
print("Patch OK → uji_demo_unified.py")
