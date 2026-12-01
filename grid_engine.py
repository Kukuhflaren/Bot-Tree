"""State Machine Grid ala Bitget (netral / long / short).

Alur:
  IDLE/INIT → hitung level → pasang limit awal → RUNNING
  RUNNING   → rekonsiliasi fill → pasang order pasangan → cek range-break
  RANGE_BREAK → cancel sisa → STOPPED
  PAUSED / ERROR

Bukan signal scalping: tidak ganti token tiap cycle; menjaga tangga order di satu simbol.
"""
from __future__ import annotations

import time
import uuid
from typing import Any

import config
import grid_state as gs
import indikator
import indikator


def _cfg(name: str, default: Any) -> Any:
    return getattr(config, name, default)


def hitung_levels(
    price_low: float,
    price_high: float,
    grid_count: int,
    mode: str,
    last_price: float,
) -> tuple[list[dict[str, Any]], float, float]:
    """Deret aritmatika dari low ke high. Return (levels, spacing, mid)."""
    if price_high <= price_low or grid_count < 2:
        raise ValueError("range/grid_count tidak valid")
    spacing = (price_high - price_low) / grid_count
    mid = (price_low + price_high) / 2.0
    levels: list[dict[str, Any]] = []
    for i in range(grid_count + 1):
        price = price_low + spacing * i
        # netral: di bawah harga → buy; di atas → sell
        # long: lebih banyak buy di bawah
        # short: lebih banyak sell di atas
        if price < last_price:
            side = "buy"
        elif price > last_price:
            side = "sell"
        else:
            continue  # skip level tepat di harga pasar
        if mode == "long" and side == "sell":
            # one-way long grid: sell hanya sebagai TP setelah punya inventory
            pass
        if mode == "short" and side == "buy":
            pass
        levels.append({
            "index": i,
            "price": float(price),
            "side": side,
            "status": gs.LV_EMPTY,
            "order_id": None,
            "client_oid": None,
            "filled_size": 0.0,
            "paired": False,
        })
    return levels, float(spacing), float(mid)


def bangun_range_dari_harga(
    last_price: float,
    atr: float | None = None,
) -> tuple[float, float]:
    """Range default dari env: GRID_RANGE_PCT atau GRID_RANGE_ATR × ATR."""
    range_pct = float(_cfg("GRID_RANGE_PCT", 2.0))
    range_atr = float(_cfg("GRID_RANGE_ATR", 0.0))
    if atr and atr > 0 and range_atr > 0:
        half = atr * range_atr
    else:
        half = last_price * (range_pct / 100.0)
    return last_price - half, last_price + half


def size_per_level(investment_usdt: float, grid_count: int, price: float) -> float:
    """Qty base per level (perkiraan)."""
    if price <= 0 or grid_count <= 0:
        return 0.0
    notional = investment_usdt / max(grid_count, 1)
    min_n = float(_cfg("DEMO_MIN_NOTIONAL_USDT", 10))
    notional = max(notional, min_n)
    return notional / price



def proposal_sesi_dari_candle(c: list[dict], *, grid_count: int | None = None) -> dict[str, Any]:
    """Dari candle: mode + price_low/high memakai klasifikasi_tren, ATR, swing.

    ok=False jika label campur / data kurang (jangan init sesi).
    """
    if not c or len(c) < 40:
        return {"ok": False, "alasan": "candle kurang dari 40"}

    tren = indikator.klasifikasi_tren(c)
    label = tren.get("label") or "campur"
    last = float(c[-1]["c"])
    atr_list = indikator.atr(c, 14)
    atr_val = float(atr_list[-1]) if atr_list else 0.0
    ph, pl = indikator.swing(c)

    mode = "neutral"
    hl = hh = None
    alasan = [f"tren={label}", f"ADX={float(tren.get('adx') or 0):.1f}"]

    if label == "bullish":
        mode = "long"
        if len(ph) >= 1 and len(pl) >= 1:
            hl, hh = indikator.batas_range(c, 1, ph, pl)
            alasan.append("range HL/HH tren bullish")
    elif label == "bearish":
        mode = "short"
        if len(ph) >= 1 and len(pl) >= 1:
            hl, hh = indikator.batas_range(c, -1, ph, pl)
            alasan.append("range HH/HL tren bearish")
    elif label == "sideways":
        mode = "neutral"
        r = indikator.batas_range_sideways(c, ph, pl)
        if r is not None:
            hl, hh = r
            alasan.append("range swing sideways")
        else:
            alasan.append("swing sideways kurang; fallback ATR/pct")
    else:
        return {
            "ok": False,
            "alasan": f"pasar {label}: tidak start grid ({tren.get('alasan')})",
            "tren": tren,
            "last_price": last,
            "atr": atr_val,
        }

    range_atr_mult = float(getattr(config, "GRID_RANGE_ATR", 0) or 0)
    range_pct = float(getattr(config, "GRID_RANGE_PCT", 2.0) or 2.0)
    if range_atr_mult > 0 and atr_val > 0:
        half = atr_val * range_atr_mult
    else:
        half = last * (range_pct / 100.0)

    if hl is None or hh is None or hh <= hl:
        hl, hh = last - half, last + half
        alasan.append("range ATR/pct fallback")
    elif (hh - hl) < half:
        mid = (hl + hh) / 2.0
        hl, hh = mid - half, mid + half
        alasan.append("range diperlebar ke minimum ATR/pct")

    if mode == "neutral" and (last <= hl or last >= hh):
        hl, hh = last - half, last + half
        alasan.append("koreksi harga di luar range")

    min_range = atr_val * float(getattr(config, "SIDEWAYS_RANGE_MIN_ATR", 2.0) or 2.0) if atr_val > 0 else 0.0
    if min_range > 0 and (hh - hl) < min_range:
        mid = (hl + hh) / 2.0
        hl, hh = mid - min_range / 2.0, mid + min_range / 2.0
        alasan.append("range >= SIDEWAYS_RANGE_MIN_ATR")

    gc = int(grid_count or getattr(config, "GRID_COUNT", 10))
    return {
        "ok": True,
        "mode": mode,
        "price_low": float(hl),
        "price_high": float(hh),
        "last_price": last,
        "atr": atr_val,
        "grid_count": gc,
        "tren": tren,
        "alasan": "; ".join(alasan),
    }

def init_session(
    symbol: str,
    last_price: float,
    *,
    mode: str | None = None,
    price_low: float | None = None,
    price_high: float | None = None,
    grid_count: int | None = None,
    atr: float | None = None,
) -> dict[str, Any]:
    mode = (mode or _cfg("GRID_MODE", "neutral")).lower()
    grid_count = int(grid_count or _cfg("GRID_COUNT", 10))
    if price_low is None or price_high is None:
        lo, hi = bangun_range_dari_harga(last_price, atr)
        price_low = float(price_low if price_low is not None else lo)
        price_high = float(price_high if price_high is not None else hi)

    state = gs.kosong(symbol, mode, price_low, price_high, grid_count)
    levels, spacing, mid = hitung_levels(price_low, price_high, grid_count, mode, last_price)
    state["levels"] = levels
    state["spacing"] = spacing
    state["mid"] = mid
    state["meta"]["last_price_init"] = last_price
    state["meta"]["investment_usdt"] = float(_cfg("GRID_INVESTMENT_USDT", _cfg("MODAL_DEMO_USDT", 40)))
    gs.set_status(state, gs.ST_INIT)
    return state


def _place_limit(
    ex: Any,
    symbol: str,
    side: str,
    price: float,
    amount: float,
    client_oid: str,
    pos_side: str,
) -> dict[str, Any]:
    """Limit post-only via create_order (UTA)."""
    params = {
        "uta": True,
        "posSide": pos_side,
        "reduceOnly": False,
        "postOnly": True,
        "clientOid": client_oid[:32],
        "marginMode": "crossed",
    }
    return ex.create_order(symbol, "limit", side, amount, price, params)


def pos_side_for(side: str, mode: str) -> str:
    """Hedge-style posSide untuk futures."""
    if side == "buy":
        return "long"
    return "short"


def place_initial_orders(ex: Any, state: dict[str, Any]) -> dict[str, Any]:
    """Pasang limit di semua level EMPTY sesuai mode. Transisi → RUNNING."""
    symbol = state["symbol"]
    mode = state.get("mode") or "neutral"
    investment = float(state.get("meta", {}).get("investment_usdt") or 40)
    grid_count = max(1, int(state.get("grid_count") or 10))
    placed = 0
    errors: list[str] = []

    for lv in state["levels"]:
        if lv.get("status") not in (gs.LV_EMPTY, gs.LV_CANCELLED):
            continue
        side = lv["side"]
        # long grid: hanya buy di init; sell dipasang setelah fill
        if mode == "long" and side != "buy":
            continue
        if mode == "short" and side != "sell":
            continue
        price = float(lv["price"])
        amount = size_per_level(investment, grid_count, price)
        if amount <= 0:
            continue
        try:
            amount = float(ex.amount_to_precision(symbol, amount))
            price = float(ex.price_to_precision(symbol, price))
        except Exception:
            pass
        if amount <= 0:
            continue
        oid = "g" + uuid.uuid4().hex[:17]
        try:
            order = _place_limit(
                ex, symbol, side, price, amount, oid,
                pos_side_for(side, mode),
            )
            lv["status"] = gs.LV_OPEN
            lv["order_id"] = order.get("id")
            lv["client_oid"] = order.get("clientOrderId") or oid
            lv["amount"] = amount
            placed += 1
        except Exception as exc:
            errors.append(f"level{lv['index']}: {type(exc).__name__}: {exc}")
            lv["status"] = gs.LV_EMPTY

    state["meta"]["last_place_errors"] = errors[-10:]
    if placed > 0:
        gs.set_status(state, gs.ST_RUNNING)
    else:
        gs.set_status(state, gs.ST_ERROR, "tidak ada order grid yang berhasil dipasang")
    return state


def _fetch_open_order_ids(ex: Any, symbol: str) -> set[str]:
    ids: set[str] = set()
    try:
        orders = ex.fetch_open_orders(symbol, params={"uta": True})
        for o in orders or []:
            if o.get("id"):
                ids.add(str(o["id"]))
            cid = o.get("clientOrderId")
            if cid:
                ids.add(str(cid))
    except Exception:
        pass
    return ids


def reconcile(ex: Any, state: dict[str, Any]) -> dict[str, Any]:
    """Deteksi fill: order open hilang → level FILLED, update inventory."""
    if state.get("status") != gs.ST_RUNNING:
        return state
    symbol = state["symbol"]
    open_ids = _fetch_open_order_ids(ex, symbol)
    for lv in state["levels"]:
        if lv.get("status") != gs.LV_OPEN:
            continue
        oid = str(lv.get("order_id") or "")
        cid = str(lv.get("client_oid") or "")
        still_open = (oid and oid in open_ids) or (cid and cid in open_ids)
        if still_open:
            continue
        # anggap filled (sederhana; produksi: cek trade history)
        lv["status"] = gs.LV_FILLED
        amt = float(lv.get("amount") or lv.get("filled_size") or 0)
        lv["filled_size"] = amt
        if lv.get("side") == "buy":
            state["inventory_base"] = float(state.get("inventory_base") or 0) + amt
        else:
            state["inventory_base"] = float(state.get("inventory_base") or 0) - amt
        state["cycle_count"] = int(state.get("cycle_count") or 0) + 1
    return state


def place_pair_orders(ex: Any, state: dict[str, Any]) -> dict[str, Any]:
    """Setelah fill di level i: pasang order lawan di level tetangga."""
    if state.get("status") != gs.ST_RUNNING:
        return state
    symbol = state["symbol"]
    mode = state.get("mode") or "neutral"
    levels = state["levels"]
    by_index = {int(lv["index"]): lv for lv in levels}
    investment = float(state.get("meta", {}).get("investment_usdt") or 40)
    grid_count = max(1, int(state.get("grid_count") or 10))
    errors: list[str] = []

    for lv in levels:
        if lv.get("status") != gs.LV_FILLED or lv.get("paired"):
            continue
        idx = int(lv["index"])
        if lv.get("side") == "buy":
            target = by_index.get(idx + 1)
            pair_side = "sell"
        else:
            target = by_index.get(idx - 1)
            pair_side = "buy"
        if not target:
            lv["paired"] = True
            continue
        if target.get("status") == gs.LV_OPEN:
            lv["paired"] = True
            continue
        # long mode: boleh sell sebagai TP; short mode: boleh buy sebagai cover
        price = float(target["price"])
        amount = float(lv.get("filled_size") or size_per_level(investment, grid_count, price))
        try:
            amount = float(ex.amount_to_precision(symbol, amount))
            price = float(ex.price_to_precision(symbol, price))
        except Exception:
            pass
        oid = "g" + uuid.uuid4().hex[:17]
        try:
            order = _place_limit(
                ex, symbol, pair_side, price, amount, oid,
                pos_side_for(pair_side, mode),
            )
            target["status"] = gs.LV_OPEN
            target["side"] = pair_side
            target["order_id"] = order.get("id")
            target["client_oid"] = order.get("clientOrderId") or oid
            target["amount"] = amount
            lv["paired"] = True
            lv["status"] = gs.LV_EMPTY  # siap cycle berikutnya di level ini
        except Exception as exc:
            errors.append(f"pair{idx}: {type(exc).__name__}: {exc}")

    state["meta"]["last_pair_errors"] = errors[-10:]
    return state


def check_range_break(state: dict[str, Any], last_price: float) -> dict[str, Any]:
    buffer_pct = float(_cfg("GRID_RANGE_BREAK_PCT", 0.3))
    lo = float(state["price_low"])
    hi = float(state["price_high"])
    buf = (hi - lo) * (buffer_pct / 100.0)
    if last_price < lo - buf or last_price > hi + buf:
        gs.set_status(state, gs.ST_RANGE_BREAK, f"harga {last_price} keluar range")
    return state


def cancel_all_grid_orders(ex: Any, state: dict[str, Any]) -> dict[str, Any]:
    symbol = state["symbol"]
    for lv in state["levels"]:
        if lv.get("status") != gs.LV_OPEN:
            continue
        oid = lv.get("order_id")
        try:
            if oid:
                ex.cancel_order(oid, symbol, params={"uta": True})
            lv["status"] = gs.LV_CANCELLED
            lv["order_id"] = None
        except Exception as exc:
            state.setdefault("meta", {}).setdefault("cancel_errors", []).append(str(exc))
    return state


def step(
    ex: Any,
    state: dict[str, Any],
    last_price: float,
    *,
    place: bool = True,
) -> dict[str, Any]:
    """Satu langkah state machine."""
    status = state.get("status") or gs.ST_IDLE

    if status in (gs.ST_IDLE, gs.ST_INIT):
        if not state.get("levels"):
            raise RuntimeError("session belum di-init (levels kosong)")
        if place:
            state = place_initial_orders(ex, state)
        return state

    if status == gs.ST_RUNNING:
        state = reconcile(ex, state)
        if place:
            state = place_pair_orders(ex, state)
        state = check_range_break(state, last_price)
        if state.get("status") == gs.ST_RANGE_BREAK and place:
            state = cancel_all_grid_orders(ex, state)
            gs.set_status(state, gs.ST_STOPPED, state.get("last_error") or "range break")
        return state

    if status == gs.ST_RANGE_BREAK:
        if place:
            state = cancel_all_grid_orders(ex, state)
            gs.set_status(state, gs.ST_STOPPED, state.get("last_error") or "range break")
        return state

    # paused / stopped / error: no-op
    return state
