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


def send_demo_order(plan: dict[str, Any]) -> dict[str, Any]:
    """Kirim 1 order limit Demo ke Bitget UTA v3 + preset TP/SL.

    Tidak memakai mapping CCXT untuk takeProfit (sering jadi string kosong → 40019).
    Memanggil endpoint UTA place-order secara native dengan takeProfit/stopLoss terisi.
    """
    accepted, reason = _demo_config_ok()
    if not accepted:
        raise RuntimeError(f"Demo execution refused: {reason}")

    ex = build_exchange()
    ex.load_markets()
    symbol = plan["symbol"]
    market = ex.market(symbol)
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
    tp_s = ex.price_to_precision(symbol, tp)
    sl_s = ex.price_to_precision(symbol, sl)
    symbol_id = market.get("id") or symbol.replace("/USDT:USDT", "USDT").replace("/", "")

    body = {
        "category": "USDT-FUTURES",
        "symbol": symbol_id,
        "orderType": "limit",
        "qty": str(amount),
        "price": str(price),
        "side": plan["side"],
        "posSide": plan["posSide"],
        "timeInForce": "post_only",
        "clientOid": plan["clientOid"],
        "marginMode": "crossed",
        "reduceOnly": "no",
        "takeProfit": str(tp_s),
        "stopLoss": str(sl_s),
        "tpTriggerBy": "mark",
        "slTriggerBy": "mark",
    }

    raw = None
    method_used = None
    errors = []
    for name in (
        "privateUtaPostTradePlaceOrder",
        "private_uta_post_trade_place_order",
        "privatePostTradePlaceOrder",
    ):
        fn = getattr(ex, name, None)
        if not callable(fn):
            continue
        try:
            raw = fn(body)
            method_used = name
            break
        except Exception as exc:
            errors.append(f"{name}: {type(exc).__name__}: {exc}")

    if raw is None:
        # Fallback terakhir: create_order TANPA takeProfit (hindari 40019),
        # lalu coba pasang strategy TPSL terpisah.
        params = {
            "uta": True,
            "posSide": plan["posSide"],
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
            tpsl_body = {
                "category": "USDT-FUTURES",
                "symbol": symbol_id,
                "type": "tpsl",
                "posSide": plan["posSide"],
                "takeProfit": str(tp_s),
                "stopLoss": str(sl_s),
                "tpTriggerBy": "mark",
                "slTriggerBy": "mark",
                "clientOid": (plan["clientOid"] + "tp")[:32],
            }
            tpsl_raw = None
            for name in (
                "privateUtaPostTradePlaceStrategyOrder",
                "private_uta_post_trade_place_strategy_order",
            ):
                fn = getattr(ex, name, None)
                if callable(fn):
                    try:
                        tpsl_raw = fn(tpsl_body)
                        break
                    except Exception as exc:
                        errors.append(f"{name}: {type(exc).__name__}: {exc}")
            return {
                **result,
                "executionGuard": guard,
                "botManagedTp": tp,
                "botManagedSl": sl,
                "presetTpSlOnExchange": bool(tpsl_raw),
                "tpslResponse": tpsl_raw,
                "utaMethod": method_used,
                "utaWarnings": errors,
            }
        except Exception as exc:
            errors.append(f"create_order: {type(exc).__name__}: {exc}")
            raise RuntimeError(
                "Gagal kirim order Demo UTA. Detail: " + " | ".join(errors[-5:])
            ) from exc

    # Normalisasi response mirip CCXT
    data = raw.get("data", raw) if isinstance(raw, dict) else raw
    order_id = None
    client_oid = plan["clientOid"]
    if isinstance(data, dict):
        order_id = data.get("orderId") or data.get("ordId")
        client_oid = data.get("clientOid") or client_oid
    return {
        "id": order_id,
        "clientOrderId": client_oid,
        "info": raw,
        "symbol": symbol,
        "side": plan["side"],
        "type": plan["orderType"],
        "price": float(price),
        "amount": float(amount),
        "executionGuard": guard,
        "botManagedTp": tp,
        "botManagedSl": sl,
        "presetTpSlOnExchange": True,
        "utaMethod": method_used,
        "takeProfit": float(tp_s),
        "stopLoss": float(sl_s),
    }



def main() -> None:
    parser = argparse.ArgumentParser(description="Phase 7 guarded Bitget Demo preflight")
    parser.add_argument("symbol", help="Base symbol or CCXT symbol, for example BTC or BTC/USDT:USDT")
    parser.add_argument("direction", choices=("LONG", "SHORT"))
    parser.add_argument("entry", type=float)
    parser.add_argument("sl", type=float)
    parser.add_argument("tp", type=float)
    parser.add_argument("notional", type=float, help="Estimated notional USDT")
    parser.add_argument("--send", action="store_true", help="Send one Demo order; all hard gates still apply")
    args = parser.parse_args()

    plan = preflight(args.symbol, args.direction, args.entry, args.sl, args.tp, args.notional)
    print(json.dumps({"preflight": plan}, indent=2, ensure_ascii=False))

    if not args.send:
        print("No exchange order sent. Re-run with --send only after demo-key configuration and manual review.")
        return
    print("Sending one order to the Bitget sandbox only...")
    response = send_demo_order(plan)
    print(json.dumps(response, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
