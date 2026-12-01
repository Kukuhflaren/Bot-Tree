"""Phase 7: guarded Bitget Demo order preflight and demo execution adapter.

Execution is disabled unless ALL of these are true:
- MODE=demo
- DRY_RUN=off
- DEMO_API=on
- a Demo API key is configured
- DEMO_CONFIRM is exactly "EUJIAN_DEMO_SAYA_PAHAM"

The adapter uses CCXT UTA/sandbox settings and never supports live MODE.
It verifies current market limits/precision and requires positive stop/TP geometry.
"""
from __future__ import annotations

import argparse
import json
import math
import time
import uuid
from decimal import Decimal
from typing import Any

import ccxt

import bitget_orders
import config
import trade_costs

CONFIRMATION_TEXT = "UJI_DEMO_SAYA_PAHAM"


def _demo_config_ok() -> tuple[bool, str]:
    if config.MODE != "demo":
        return False, "MODE must be demo"
    if config.DRY_RUN:
        return False, "DRY_RUN must be off"
    if not getattr(config, "DEMO_API", False):
        return False, "DEMO_API must be on"
    if getattr(config, "LIVE_CONFIRM", ""):
        # Live confirmation must never be accepted as demo confirmation.
        pass
    if getattr(config, "DEMO_CONFIRM", "") != CONFIRMATION_TEXT:
        return False, f"DEMO_CONFIRM must be exactly {CONFIRMATION_TEXT}"
    if not (config.BITGET_API_KEY and config.BITGET_SECRET_KEY and config.BITGET_PASSPHRASE):
        return False, "Demo API key, secret and passphrase are required"
    return True, "demo execution configuration accepted"


def build_exchange() -> Any:
    exchange = ccxt.bitget({
        "apiKey": config.BITGET_API_KEY,
        "secret": config.BITGET_SECRET_KEY,
        "password": config.BITGET_PASSPHRASE,
        "enableRateLimit": True,
        "timeout": 20000,
        "options": {
            "defaultType": "swap",
            "uta": True,
        },
    })
    exchange.set_sandbox_mode(True)
    exchange.has["fetchCurrencies"] = False
    return exchange


def ccxt_symbol(name: str) -> str:
    name = name.upper().replace("USDT/USDT", "USDT")
    if "/" in name:
        return name
    return f"{name}/USDT:USDT"


def selisih_jam_server_ms(exchange: Any) -> int:
    """Selisih jam server - jam perangkat (ms). Timestamp order book berasal dari jam exchange, jadi
    membandingkannya langsung dengan jam HP/PC menolak order book yang sebenarnya segar. 0 bila gagal."""
    cache = getattr(exchange, "_bt_selisih_jam_ms", None)
    if cache is not None and time.time() - cache[1] < 300:
        return int(cache[0])
    try:
        t0 = time.time()
        server_ms = float(exchange.fetch_time())
        t1 = time.time()
        selisih = int(server_ms - ((t0 + t1) / 2) * 1000)
    except Exception:
        return 0
    try:
        exchange._bt_selisih_jam_ms = (selisih, time.time())
    except Exception:
        pass
    return selisih


def _execution_guard(
    exchange: Any, symbol: str, direction: str, entry: float, tp: float, notional: float,
) -> dict[str, float]:
    thresholds = (
        config.DEMO_MAKER_FEE_BPS,
        config.DEMO_TAKER_FEE_BPS,
        config.DEMO_MIN_NET_BPS,
        config.DEMO_MAX_SPREAD_BPS,
        config.DEMO_MIN_BOOK_DEPTH_MULTIPLE,
        config.DEMO_MAX_HOLD_HOURS,
        config.DEMO_BOOK_MAX_AGE_SECONDS,
    )
    if any(not math.isfinite(value) or value < 0 for value in thresholds):
        raise bitget_orders.OrderPlanError("Konfigurasi biaya/market Demo harus finite dan non-negatif")
    if config.DEMO_MIN_BOOK_DEPTH_MULTIPLE < 1 or config.DEMO_MAX_HOLD_HOURS <= 0:
        raise bitget_orders.OrderPlanError("Depth minimum harus >=1× dan time-exit harus positif")
    market = exchange.market(symbol)
    contract_size = float(market.get("contractSize") or 1)
    try:
        book = exchange.fetch_order_book(symbol, limit=20)
        metrics = trade_costs.order_book_metrics(
            book,
            notional,
            contract_size,
            int(exchange.milliseconds()) + selisih_jam_server_ms(exchange),
            config.DEMO_BOOK_MAX_AGE_SECONDS,
            config.DEMO_MIN_BOOK_DEPTH_MULTIPLE,
            config.DEMO_BOOK_FUTURE_TOLERANCE_SECONDS,
        )
    except Exception as exc:
        raise bitget_orders.OrderPlanError(
            f"Order book Demo tidak memenuhi pemeriksaan real-time: {type(exc).__name__}: {exc}"
        ) from exc
    if metrics["spread_bps"] > config.DEMO_MAX_SPREAD_BPS:
        raise bitget_orders.OrderPlanError(
            f"Spread {metrics['spread_bps']:.2f} bps melebihi batas "
            f"{config.DEMO_MAX_SPREAD_BPS:.2f} bps"
        )
    if direction == "LONG" and entry >= metrics["best_ask"]:
        raise bitget_orders.OrderPlanError("Harga LONG marketable; post-only entry ditolak sebelum submit")
    if direction == "SHORT" and entry <= metrics["best_bid"]:
        raise bitget_orders.OrderPlanError("Harga SHORT marketable; post-only entry ditolak sebelum submit")

    try:
        funding = exchange.fetch_funding_rate(symbol)
        funding_rate = float(funding["fundingRate"])
    except Exception as exc:
        raise bitget_orders.OrderPlanError(
            f"Funding rate Demo tidak tersedia untuk estimasi biaya: {type(exc).__name__}: {exc}"
        ) from exc
    if not math.isfinite(funding_rate):
        raise bitget_orders.OrderPlanError("Funding rate Demo tidak valid")
    funding_cost_bps = (
        abs(funding_rate) * 10_000 * config.DEMO_MAX_HOLD_HOURS / 8
    )
    gross_bps, net_bps = trade_costs.estimated_net_bps(
        direction,
        entry,
        tp,
        config.DEMO_MAKER_FEE_BPS,
        config.DEMO_TAKER_FEE_BPS,
        metrics["estimated_round_trip_book_cost_bps"],
        funding_cost_bps,
    )
    if net_bps < config.DEMO_MIN_NET_BPS:
        raise bitget_orders.OrderPlanError(
            f"Estimasi net {net_bps:.2f} bps di bawah minimum "
            f"{config.DEMO_MIN_NET_BPS:.2f} bps"
        )
    return {
        **metrics,
        "funding_rate": funding_rate,
        "funding_cost_bps": funding_cost_bps,
        "gross_reward_bps": gross_bps,
        "entry_fee_bps": config.DEMO_MAKER_FEE_BPS,
        "exit_fee_bps": config.DEMO_TAKER_FEE_BPS,
        "estimated_net_bps": net_bps,
        "minimum_net_bps": config.DEMO_MIN_NET_BPS,
    }


def ukur_order(ex: Any, sym: str, market: dict[str, Any], entry: float,
               notional_usdt: float, min_n: Decimal) -> tuple[Decimal, Decimal, bool]:
    """Hitung jumlah kontrak & notional setelah pembulatan presisi bursa.

    Kebijakan ukuran (auto-bump ke minimum) ada di risk.adjust_notional_for_exchange_min dan dipanggil
    runner sebelum preflight. Di sini hanya jaring pengaman pembulatan: amount_to_precision memotong ke
    bawah, sehingga order yang tepat di atas minimum bisa jatuh di bawahnya. Bila itu terjadi, kontrak
    dinaikkan secukupnya, selama notional tetap <= hard cap (risk.hard_cap_notional).
    Return (kontrak, notional, dinaikkan).
    """
    import risk

    contract_size = Decimal(str(market.get("contractSize") or 1))
    unit = Decimal(str(entry)) * contract_size

    def bulatkan(notional: Decimal) -> tuple[Decimal, Decimal]:
        kontrak = Decimal(ex.amount_to_precision(sym, float(notional / unit)))
        return kontrak, kontrak * unit

    kontrak, nilai = bulatkan(Decimal(str(notional_usdt)))
    if kontrak > 0 and nilai >= min_n:
        return kontrak, nilai, False
    cap = Decimal(str(risk.hard_cap_notional(float(config.MODAL_DEMO_USDT))))
    target = max(Decimal(str(notional_usdt)), min_n) * Decimal("1.02")
    for _ in range(300):    # naik 5% per langkah sampai melewati langkah kontrak terkecil
        kontrak, nilai = bulatkan(target)
        if kontrak > 0 and nilai >= min_n:
            break
        target *= Decimal("1.05")
    else:
        raise bitget_orders.OrderPlanError("Tidak bisa mencapai minimum order Demo dengan presisi pasar ini")
    if nilai > cap:
        raise bitget_orders.OrderPlanError(
            f"Minimum order {nilai} USDT melebihi hard cap {cap:.2f} USDT "
            f"(DEMO_NOTIONAL_CAP_PCT={config.DEMO_NOTIONAL_CAP_PCT:g}% dari modal x leverage)"
        )
    return kontrak, nilai, True


def preflight(symbol: str, direction: str, entry: float, sl: float, tp: float,
              notional_usdt: float) -> dict[str, Any]:
    """Build and validate a demo limit plan without sending an order."""
    ex = build_exchange() if _demo_config_ok()[0] else ccxt.bitget({
        "enableRateLimit": True,
        "timeout": 20000,
        "options": {"defaultType": "swap", "uta": True},
    })
    ex.load_markets()
    sym = ccxt_symbol(symbol)
    market = ex.market(sym)
    min_n = bitget_orders.market_min_notional(market, entry)
    if min_n is None:
        raise bitget_orders.OrderPlanError("Demo minimum order notional is unknown")

    direction = direction.upper()
    if direction == "LONG":
        if not (sl < entry < tp):
            raise bitget_orders.OrderPlanError("LONG requires SL < entry < TP")
        side = "buy"
    elif direction == "SHORT":
        if not (tp < entry < sl):
            raise bitget_orders.OrderPlanError("SHORT requires TP < entry < SL")
        side = "sell"
    else:
        raise bitget_orders.OrderPlanError("direction must be LONG or SHORT")

    actual_contracts, actual_notional, dinaikkan = ukur_order(ex, sym, market, entry, notional_usdt, min_n)
    execution_guard = _execution_guard(
        ex, sym, direction, entry, tp, float(actual_notional),
    )

    plan = {
        "symbol": sym,
        "side": side,
        "orderType": "limit",
        "price": entry,
        "amountContracts": float(actual_contracts),
        "estimatedNotionalUSDT": float(actual_notional),
        "minimumNotionalUSDT": float(min_n),
        "notionalDiminta": float(notional_usdt),
        "notionalDinaikkanKeMinimum": dinaikkan,
        "takeProfitTriggerPrice": tp,
        "stopLossTriggerPrice": sl,
        "triggerType": "mark_price",
        "marginMode": "crossed",
        "posSide": "long" if direction == "LONG" else "short",
        "reduceOnly": False,
        "clientOid": "bt-" + uuid.uuid4().hex[:18],
        "executionGuard": execution_guard,
    }
    return plan


def _symbol_id(ex: Any, symbol: str) -> str:
    market = ex.market(symbol)
    return str(market.get("id") or symbol.replace("/USDT:USDT", "USDT").replace("/", ""))


def _call_uta(ex: Any, method_names: tuple[str, ...], body: dict[str, Any]) -> tuple[Any, str, list[str]]:
    """Coba beberapa nama method CCXT private UTA; return (raw, method, errors)."""
    errors: list[str] = []
    for name in method_names:
        fn = getattr(ex, name, None)
        if not callable(fn):
            continue
        try:
            return fn(body), name, errors
        except Exception as exc:
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
    return None, "", errors


def attach_tpsl(
    ex: Any,
    symbol: str,
    pos_side: str,
    take_profit: float,
    stop_loss: float,
    client_oid: str | None = None,
) -> dict[str, Any]:
    """Pasang TP/SL penuh pada posisi yang sudah ada (UTA place-strategy-order type=tpsl).

    Wajib dipanggil SETELAH entry terisi / posisi terbuka. Preset di place-order
    sering tidak menempel di Demo Bitget.
    """
    if take_profit <= 0 or stop_loss <= 0:
        raise RuntimeError("TP/SL tidak valid untuk attach_tpsl")
    symbol_id = _symbol_id(ex, symbol)
    tp_s = ex.price_to_precision(symbol, take_profit)
    sl_s = ex.price_to_precision(symbol, stop_loss)
    oid = (client_oid or ("bt-tpsl-" + uuid.uuid4().hex[:12]))[:32]

    # Docs contoh: category usdt-futures; place-order memakai USDT-FUTURES — coba keduanya.
    bodies = []
    for cat in ("USDT-FUTURES", "usdt-futures"):
        bodies.append({
            "category": cat,
            "symbol": symbol_id,
            "type": "tpsl",
            "tpslMode": "full",
            "posSide": pos_side,
            "takeProfit": str(tp_s),
            "stopLoss": str(sl_s),
            "tpTriggerBy": "mark",
            "slTriggerBy": "mark",
            "tpOrderType": "market",
            "slOrderType": "market",
            "clientOid": oid,
        })

    methods = (
        "privateUtaPostTradePlaceStrategyOrder",
        "private_uta_post_trade_place_strategy_order",
        "privatePostTradePlaceStrategyOrder",
        "private_post_trade_place_strategy_order",
    )
    errors: list[str] = []
    for body in bodies:
        raw, method, errs = _call_uta(ex, methods, body)
        errors.extend(errs)
        if raw is not None:
            return {
                "ok": True,
                "method": method,
                "body": body,
                "response": raw,
                "takeProfit": float(tp_s),
                "stopLoss": float(sl_s),
            }

    # Fallback request generik
    for body in bodies:
        try:
            raw = ex.request("trade/place-strategy-order", "private", "POST", body)
            return {
                "ok": True,
                "method": "request:trade/place-strategy-order",
                "body": body,
                "response": raw,
                "takeProfit": float(tp_s),
                "stopLoss": float(sl_s),
            }
        except Exception as exc:
            errors.append(f"request: {type(exc).__name__}: {exc}")

    return {"ok": False, "errors": errors[-8:], "takeProfit": float(tp_s), "stopLoss": float(sl_s)}


def send_demo_order(plan: dict[str, Any]) -> dict[str, Any]:
    """Kirim entry limit Demo, lalu WAJIB pasang TP/SL via strategy order.

    Bitget Demo sering mengabaikan preset takeProfit/stopLoss di place-order
    (riwayat order menampilkan --/--). Strategy type=tpsl menempel ke posisi.
    """
    accepted, reason = _demo_config_ok()
    if not accepted:
        raise RuntimeError(f"Demo execution refused: {reason}")

    ex = build_exchange()
    ex.load_markets()
    symbol = plan["symbol"]
    direction = "LONG" if plan["side"] == "buy" else "SHORT"
    guard = _execution_guard(
        ex,
        symbol,
        direction,
        float(plan["price"]),
        float(plan["takeProfitTriggerPrice"]),
        float(plan["estimatedNotionalUSDT"]),
    )

    tp = float(plan["takeProfitTriggerPrice"])
    sl = float(plan["stopLossTriggerPrice"])
    if tp <= 0 or sl <= 0:
        raise RuntimeError("TP/SL plan tidak valid")

    price = ex.price_to_precision(symbol, float(plan["price"]))
    amount = ex.amount_to_precision(symbol, float(plan["amountContracts"]))
    symbol_id = _symbol_id(ex, symbol)
    pos_side = plan["posSide"]

    # --- 1) ENTRY + preset TP/SL di place-order (untuk order belum terisi) ---
    tp_s = ex.price_to_precision(symbol, tp)
    sl_s = ex.price_to_precision(symbol, sl)
    entry_body = {
        "category": "USDT-FUTURES",
        "symbol": symbol_id,
        "orderType": "limit",
        "qty": str(amount),
        "price": str(price),
        "side": plan["side"],
        "posSide": pos_side,
        "timeInForce": "post_only",
        "clientOid": plan["clientOid"],
        "marginMode": "crossed",
        "reduceOnly": "no",
        # Preset TP/SL (native UTA — jangan lewat mapping CCXT unified)
        "takeProfit": str(tp_s),
        "stopLoss": str(sl_s),
        "tpTriggerBy": "mark",
        "slTriggerBy": "mark",
        "tpOrderType": "market",
        "slOrderType": "market",
    }

    raw = None
    method_used = None
    errors: list[str] = []
    for name in (
        "privateUtaPostTradePlaceOrder",
        "private_uta_post_trade_place_order",
        "privatePostTradePlaceOrder",
    ):
        fn = getattr(ex, name, None)
        if not callable(fn):
            continue
        try:
            raw = fn(entry_body)
            method_used = name
            break
        except Exception as exc:
            errors.append(f"{name}: {type(exc).__name__}: {exc}")

    # Jika native menolak karena takeProfit, coba entry tanpa TP lalu modify/strategy
    if raw is None and any("takeProfit" in e or "40019" in e for e in errors):
        body2 = {k: v for k, v in entry_body.items()
                 if k not in ("takeProfit", "stopLoss", "tpTriggerBy", "slTriggerBy", "tpOrderType", "slOrderType")}
        for name in (
            "privateUtaPostTradePlaceOrder",
            "private_uta_post_trade_place_order",
            "privatePostTradePlaceOrder",
        ):
            fn = getattr(ex, name, None)
            if not callable(fn):
                continue
            try:
                raw = fn(body2)
                method_used = name + "_no_preset_tpsl"
                break
            except Exception as exc:
                errors.append(f"{name}/no-tpsl: {type(exc).__name__}: {exc}")

    result: dict[str, Any]
    order_id = None
    client_oid = plan["clientOid"]
    if raw is None:
        params = {
            "uta": True,
            "posSide": pos_side,
            "reduceOnly": False,
            "postOnly": True,
            "clientOid": plan["clientOid"],
            "marginMode": "crossed",
        }
        try:
            result = ex.create_order(
                symbol, plan["orderType"], plan["side"],
                float(amount), float(price), params,
            )
            method_used = "create_order_entry_only"
            order_id = result.get("id")
            client_oid = result.get("clientOrderId") or client_oid
        except Exception as exc:
            errors.append(f"create_order: {type(exc).__name__}: {exc}")
            raise RuntimeError(
                "Gagal kirim entry Demo. Detail: " + " | ".join(errors[-5:])
            ) from exc
    else:
        data = raw.get("data", raw) if isinstance(raw, dict) else raw
        if isinstance(data, dict):
            order_id = data.get("orderId") or data.get("ordId")
            client_oid = data.get("clientOid") or client_oid
        result = {
            "id": order_id,
            "clientOrderId": client_oid,
            "info": raw,
            "symbol": symbol,
            "side": plan["side"],
            "type": plan["orderType"],
            "price": float(price),
            "amount": float(amount),
        }

    # --- 2) Modify-order: tempel TP/SL ke order yang masih open (belum terisi) ---
    modify_resp = None
    if order_id or client_oid:
        mod_body = {
            "category": "USDT-FUTURES",
            "symbol": symbol_id,
            "takeProfit": str(tp_s),
            "stopLoss": str(sl_s),
            "tpTriggerBy": "mark",
            "slTriggerBy": "mark",
            "tpOrderType": "market",
            "slOrderType": "market",
        }
        if order_id:
            mod_body["orderId"] = str(order_id)
        else:
            mod_body["clientOid"] = str(client_oid)
        for name in (
            "privateUtaPostTradeModifyOrder",
            "private_uta_post_trade_modify_order",
            "privatePostTradeModifyOrder",
        ):
            fn = getattr(ex, name, None)
            if not callable(fn):
                continue
            try:
                modify_resp = fn(mod_body)
                break
            except Exception as exc:
                errors.append(f"{name}: {type(exc).__name__}: {exc}")
        if modify_resp is None:
            try:
                modify_resp = ex.request("trade/modify-order", "private", "POST", mod_body)
            except Exception as exc:
                errors.append(f"modify-order: {type(exc).__name__}: {exc}")

    # --- 3) Strategy TPSL (berhasil hanya jika posisi sudah ada / order terisi) ---
    time.sleep(1.2)
    tpsl = attach_tpsl(
        ex, symbol, pos_side, tp, sl,
        client_oid=(str(plan["clientOid"]) + "tp")[:32],
    )
    if not tpsl.get("ok"):
        time.sleep(2.0)
        tpsl = attach_tpsl(
            ex, symbol, pos_side, tp, sl,
            client_oid=(str(plan["clientOid"]) + "t2")[:32],
        )

    preset_ok = bool(modify_resp) or bool(tpsl.get("ok")) or ("no_preset_tpsl" not in (method_used or ""))
    return {
        **result,
        "executionGuard": guard,
        "botManagedTp": tp,
        "botManagedSl": sl,
        "presetTpSlOnExchange": preset_ok,
        "modifyResponse": modify_resp,
        "tpslResponse": tpsl,
        "utaMethod": method_used,
        "utaWarnings": errors[-12:],
        "takeProfit": float(tp_s),
        "stopLoss": float(sl_s),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Phase 7 guarded Bitget Demo preflight / attach TP-SL")
    parser.add_argument("symbol", nargs="?", help="Base symbol atau CCXT, mis. BTC atau BTC/USDT:USDT")
    parser.add_argument("direction", nargs="?", choices=("LONG", "SHORT"))
    parser.add_argument("entry", nargs="?", type=float)
    parser.add_argument("sl", nargs="?", type=float)
    parser.add_argument("tp", nargs="?", type=float)
    parser.add_argument("notional", nargs="?", type=float, help="Notional USDT (untuk --send)")
    parser.add_argument("--send", action="store_true", help="Kirim entry + pasang TP/SL")
    parser.add_argument(
        "--attach-tpsl",
        action="store_true",
        help="Hanya pasang TP/SL pada posisi yang sudah ada: SYMBOL DIRECTION TP SL",
    )
    args = parser.parse_args()

    if args.attach_tpsl:
        if not args.symbol or not args.direction or args.entry is None or args.sl is None:
            # interpret: symbol direction tp sl  (entry slot = tp, sl slot = sl)
            raise SystemExit(
                "Pakai: python demo_phase7.py BTC LONG 60627 60225 --attach-tpsl\n"
                "  argumen: SYMBOL DIRECTION TP SL --attach-tpsl"
            )
        # Untuk --attach-tpsl: entry=TP, sl=SL (urutan ramah: TP lalu SL di CLI sering tertukar)
        # Konvensi jelas: python demo_phase7.py SYMBOL DIRECTION TP SL --attach-tpsl
        # mapping: entry->tp, sl->sl  (tp arg tidak dipakai)
        tp_val = float(args.entry)
        sl_val = float(args.sl)
        accepted, reason = _demo_config_ok()
        if not accepted:
            raise SystemExit(reason)
        ex = build_exchange()
        ex.load_markets()
        sym = ccxt_symbol(args.symbol)
        pos = "long" if args.direction == "LONG" else "short"
        # Jika user kirim 5 angka, prioritaskan args.tp sebagai TP
        if args.tp is not None and args.notional is None:
            # form: SYMBOL DIR TP SL  -> entry=TP, sl=SL, tp=None notional=None  OK
            pass
        if args.tp is not None and args.notional is not None:
            # form full — jangan dipakai untuk attach
            tp_val = float(args.tp)
            sl_val = float(args.sl)
        out = attach_tpsl(ex, sym, pos, tp_val, sl_val)
        print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
        if not out.get("ok"):
            raise SystemExit(1)
        return

    if args.symbol is None or args.direction is None or args.entry is None or args.sl is None or args.tp is None or args.notional is None:
        parser.error("untuk preflight/send: SYMBOL DIRECTION ENTRY SL TP NOTIONAL [--send]")

    plan = preflight(args.symbol, args.direction, args.entry, args.sl, args.tp, args.notional)
    print(json.dumps({"preflight": plan}, indent=2, ensure_ascii=False))

    if not args.send:
        print("No exchange order sent. Re-run with --send only after demo-key configuration and manual review.")
        return
    print("Sending entry + attach TP/SL to Bitget Demo...")
    response = send_demo_order(plan)
    print(json.dumps(response, indent=2, ensure_ascii=False, default=str))
    if not response.get("presetTpSlOnExchange"):
        print(
            "PERINGATAN: entry mungkin berhasil tetapi TP/SL strategy gagal. "
            "Cek tpslResponse.errors lalu jalankan:\n"
            f"  python demo_phase7.py {args.symbol} {args.direction} {args.tp} {args.sl} --attach-tpsl"
        )




if __name__ == "__main__":
    main()
