"""State Machine Grid ala Bitget (netral / long / short) untuk Demo UTA.

Alur:
  IDLE/INIT -> hitung level -> pasang limit awal -> RUNNING
  RUNNING   -> rekonsiliasi fill (TERVERIFIKASI) -> pasang order pasangan -> cek range-break
  RANGE_BREAK -> cancel sisa + tutup posisi -> STOPPED
  PAUSED / ERROR

Aturan level: 1 garis harga = maksimal 1 order. Fill BUY di garis i -> SELL (close) di garis i+1.
Fill SELL di garis i -> BUY (close) di garis i-1. Setelah close terisi -> order pembuka dipasang
lagi di garis asal (pair_of). Setiap order punya "leg" (long/short) supaya di mode hedge
order penutup memakai posSide posisi yang benar + reduceOnly.
"""
from __future__ import annotations

import time
import uuid
from typing import Any

import config
import grid_state as gs
import indikator

import ccxt

# penolakan "bisnis": jangan dicoba ulang lewat jalur lain (menyamarkan penyebab / bisa menggandakan order)
_BISNIS_TOLAK = (ccxt.InvalidOrder, ccxt.InsufficientFunds, ccxt.AuthenticationError, ccxt.PermissionDenied)

PREFIX = "g"  # semua clientOid grid diawali huruf ini (dipakai deteksi ghost)


def _cfg(name: str, default: Any) -> Any:
    return getattr(config, name, default)


# ------------------------------------------------------------------ level
def hitung_levels(
    price_low: float, price_high: float, grid_count: int, mode: str, last_price: float,
) -> tuple[list[dict[str, Any]], float, float]:
    """Deret aritmatika low->high. Return (levels, spacing, mid).

    Level di bawah harga = calon BUY pembuka (long), di atas = calon SELL pembuka (short).
    mode long: hanya BUY yang "armed"; short: hanya SELL; neutral: keduanya.
    """
    if price_high <= price_low or grid_count < 2:
        raise ValueError("range/grid_count tidak valid")
    spacing = (price_high - price_low) / grid_count
    mid = (price_low + price_high) / 2.0
    levels: list[dict[str, Any]] = []
    for i in range(grid_count + 1):
        price = price_low + spacing * i
        side = "buy" if price < last_price else "sell"
        # level terlalu dekat harga pasar tetap ADA (jadi garis pasangan), hanya tidak di-arm awal:
        # post-only di sana hampir pasti ditolak; replace_missing_open_orders memasangnya nanti.
        dekat = abs(price - last_price) < spacing * 0.15
        armed = (not dekat) and (
            mode == "neutral"
            or (mode == "long" and side == "buy")
            or (mode == "short" and side == "sell")
        )
        levels.append({
            "index": i, "price": float(price), "side": side,
            "role": "open", "leg": "long" if side == "buy" else "short",
            "open_side": side, "open_leg": "long" if side == "buy" else "short",  # TETAP; side/leg di atas = order saat ini
            "armed": armed, "status": gs.LV_EMPTY,
            "order_id": None, "client_oid": None,
            "amount": 0.0, "filled_size": 0.0,
            "paired": False, "blocked_by": None, "pair_of": None, "entry_price": None,
        })
    return levels, float(spacing), float(mid)


def bangun_range_dari_harga(last_price: float, atr: float | None = None) -> tuple[float, float]:
    range_pct = float(_cfg("GRID_RANGE_PCT", 2.0))
    range_atr = float(_cfg("GRID_RANGE_ATR", 0.0))
    if atr and atr > 0 and range_atr > 0:
        half = atr * range_atr
    else:
        half = last_price * (range_pct / 100.0)
    return last_price - half, last_price + half


def hitung_ukuran(
    grid_count: int, investment_usdt: float, *, min_exchange: float = 0.0,
    price_low: float | None = None, price_high: float | None = None,
) -> tuple[int, float, str]:
    """Kurangi grid_count sampai (a) notional per level >= minimum bursa/bot dan
    (b) jarak level >= trade_costs.min_grid_spacing_pct (fee-aware). Return (grid_count, notional/level, catatan).

    Total notional dibatasi risk.hard_cap_notional (DEMO_NOTIONAL_CAP_PCT% x modal x leverage)."""
    import risk
    import trade_costs
    cap = risk.hard_cap_notional(investment_usdt)
    floor = max(float(_cfg("DEMO_MIN_NOTIONAL_USDT", 10)), float(min_exchange or 0))
    need = floor * max(1.0, float(_cfg("DEMO_NOTIONAL_MIN_MULT", 1.2)))
    min_sp = trade_costs.min_grid_spacing_pct()
    mid = (price_low + price_high) / 2.0 if price_low and price_high else 0.0

    def spacing(gc: int) -> float:
        return ((price_high - price_low) / gc / mid) if mid > 0 else 1.0

    gc, alasan = int(grid_count), ""
    while gc >= 2 and (cap / (gc + 1) < need or spacing(gc) < min_sp):
        gc -= 1
    if gc < 2:
        if mid > 0 and spacing(2) < min_sp:
            alasan = f"range terlalu sempit: jarak {spacing(2):.3%} < minimum fee-aware {min_sp:.3%}"
        else:
            alasan = f"modal terlalu kecil: cap {cap:.2f} USDT / level minimum {need:.2f} USDT"
        return 0, 0.0, alasan
    note = "" if gc == grid_count else f"grid_count dikurangi {grid_count}->{gc} (min notional / fee-aware spacing)"
    return gc, cap / (gc + 1), note


def size_per_level(notional: float, price: float) -> float:
    return notional / price if price > 0 else 0.0


# ------------------------------------------------------------------ proposal (Loop A)
def proposal_sesi_dari_candle(c: list[dict], *, grid_count: int | None = None) -> dict[str, Any]:
    """Dari candle: mode + price_low/high memakai klasifikasi_tren, ATR, swing.

    ok=False jika label campur / data kurang (jangan init sesi)."""
    if not c or len(c) < 40:
        return {"ok": False, "alasan": "candle kurang dari 40"}

    tren = indikator.klasifikasi_tren(c)
    label = tren.get("label") or "campur"
    last = float(c[-1]["c"])
    atr_val = float(indikator.atr(c, int(_cfg("ATR_PERIOD", 14))) or 0.0)  # atr() mengembalikan float
    ph, pl = indikator.swing(c)

    base = {"tren": tren, "last_price": last, "atr": atr_val, "label": label}
    mode, hl, hh = "neutral", None, None
    alasan = [f"tren={label}", f"ADX={float(tren.get('adx') or 0):.1f}"]

    if label == "bullish":
        mode = "long"
        if ph and pl:
            hl, hh = indikator.batas_range(c, 1, ph, pl)
            alasan.append("range HL/HH tren bullish")
    elif label == "bearish":
        mode = "short"
        if ph and pl:
            hl, hh = indikator.batas_range(c, -1, ph, pl)
            alasan.append("range HH/HL tren bearish")
    elif label == "sideways":
        if not _cfg("SIDEWAYS_ENABLED", True):
            return {**base, "ok": False, "alasan": "sideways dimatikan (SIDEWAYS_ENABLED=off)"}
        r = indikator.batas_range_sideways(c, ph, pl)
        if r is not None:
            hl, hh = r
            alasan.append("range swing sideways")
        else:
            alasan.append("swing sideways kurang; fallback ATR/pct")
    else:
        return {**base, "ok": False,
                "alasan": f"pasar {label}: tidak start grid ({tren.get('alasan')})"}

    range_atr_mult = float(_cfg("GRID_RANGE_ATR", 0) or 0)
    range_pct = float(_cfg("GRID_RANGE_PCT", 2.0) or 2.0)
    half = atr_val * range_atr_mult if (range_atr_mult > 0 and atr_val > 0) else last * (range_pct / 100.0)

    if hl is None or hh is None or hh <= hl:
        hl, hh = last - half, last + half
        alasan.append("range ATR/pct fallback")
    elif (hh - hl) < half:
        mid = (hl + hh) / 2.0
        hl, hh = mid - half, mid + half
        alasan.append("range diperlebar ke minimum ATR/pct")

    min_range = atr_val * float(_cfg("SIDEWAYS_RANGE_MIN_ATR", 2.0) or 2.0) if atr_val > 0 else 0.0
    if min_range > 0 and (hh - hl) < min_range:
        mid = (hl + hh) / 2.0
        hl, hh = mid - min_range / 2.0, mid + min_range / 2.0
        alasan.append("range >= SIDEWAYS_RANGE_MIN_ATR")

    # harga harus berada DI DALAM range, kalau tidak grid tidak punya sisi beli/jual yang masuk akal
    if not (hl < last < hh):
        if mode == "neutral":
            hl, hh = last - half, last + half
            alasan.append("koreksi: harga di luar range")
        else:
            return {**base, "ok": False,
                    "alasan": f"harga {last:.4f} di luar range {hl:.4f}-{hh:.4f}; tunggu pullback"}

    gc = int(grid_count or _cfg("GRID_COUNT", 10))
    return {**base, "ok": True, "mode": mode, "price_low": float(hl), "price_high": float(hh),
            "grid_count": gc, "alasan": "; ".join(alasan)}


def init_session(
    symbol: str, last_price: float, *, mode: str | None = None,
    price_low: float | None = None, price_high: float | None = None,
    grid_count: int | None = None, atr: float | None = None, min_exchange: float = 0.0,
) -> dict[str, Any]:
    mode = (mode or _cfg("GRID_MODE", "neutral")).lower()
    grid_count = int(grid_count or _cfg("GRID_COUNT", 10))
    if price_low is None or price_high is None:
        lo, hi = bangun_range_dari_harga(last_price, atr)
        price_low = float(price_low if price_low is not None else lo)
        price_high = float(price_high if price_high is not None else hi)

    investment = float(_cfg("GRID_INVESTMENT_USDT", _cfg("MODAL_DEMO_USDT", 40)))
    gc, notional, note = hitung_ukuran(
        grid_count, investment, min_exchange=min_exchange, price_low=price_low, price_high=price_high,
    )
    state = gs.kosong(symbol, mode, price_low, price_high, gc or grid_count)
    state["meta"].update({
        "last_price_init": last_price, "investment_usdt": investment,
        "notional_per_level": notional, "atr": float(atr or 0.0), "ukuran_catatan": note,
        "init_mode": mode, "started_at": gs._now(),
        "spacing_pct": (price_high - price_low) / gc / ((price_low + price_high) / 2.0) if gc else 0.0,
    })
    if gc == 0:
        gs.set_status(state, gs.ST_ERROR, note)
        return state
    levels, spacing, mid = hitung_levels(price_low, price_high, gc, mode, last_price)
    state["levels"], state["spacing"], state["mid"] = levels, spacing, mid
    gs.set_status(state, gs.ST_INIT)
    return state


# ------------------------------------------------------------------ order
def _pos_side(leg: str) -> str | None:
    return leg if _cfg("GRID_POS_MODE", "hedge") == "hedge" else None


def _place_limit(ex: Any, symbol: str, side: str, price: float, amount: float, client_oid: str,
                 leg: str, reduce_only: bool, post_only: bool = True) -> dict[str, Any]:
    """Limit order UTA. Coba body native UTA v3 (sama seperti demo_phase7), fallback ke ccxt create_order.
    Error dari kedua jalur digabung supaya penyebab gagal terlihat jelas di log."""
    pos_side = _pos_side(leg)
    body = {
        "category": "USDT-FUTURES",
        "symbol": str(ex.market(symbol).get("id") or symbol),
        "orderType": "limit", "qty": str(amount), "price": str(price), "side": side,
        "timeInForce": "post_only" if post_only else "gtc",
        "clientOid": client_oid[:32], "reduceOnly": "yes" if reduce_only else "no",
    }
    if pos_side:
        body["posSide"] = pos_side
    errors: list[str] = []
    for name in ("privateUtaPostTradePlaceOrder", "private_uta_post_trade_place_order"):
        fn = getattr(ex, name, None)
        if not callable(fn):
            continue
        try:
            raw = fn(body)
            data = raw.get("data", raw) if isinstance(raw, dict) else {}
            oid = (data or {}).get("orderId") or (data or {}).get("ordId")
            if not oid:
                raise RuntimeError(f"respons tanpa orderId: {raw}")
            return {"id": str(oid), "clientOrderId": (data or {}).get("clientOid") or client_oid}
        except Exception as exc:
            errors.append(f"native: {type(exc).__name__}: {exc}")
            if isinstance(exc, _BISNIS_TOLAK):  # ditolak exchange (dana/post-only/order) -> fallback tidak akan membantu
                raise RuntimeError(" | ".join(errors)) from exc
        break
    params: dict[str, Any] = {"uta": True, "reduceOnly": reduce_only, "postOnly": post_only,
                              "clientOrderId": client_oid[:32]}
    if pos_side:
        params["posSide"] = pos_side
    try:
        return ex.create_order(symbol, "limit", side, amount, price, params)
    except Exception as exc:
        errors.append(f"ccxt: {type(exc).__name__}: {exc}")
        raise RuntimeError(" | ".join(errors)) from exc


def _round(ex: Any, symbol: str, price: float, amount: float) -> tuple[float, float]:
    try:
        return float(ex.price_to_precision(symbol, price)), float(ex.amount_to_precision(symbol, amount))
    except Exception:
        return price, amount


def _new_oid() -> str:
    return PREFIX + uuid.uuid4().hex[:17]


def place_initial_orders(ex: Any, state: dict[str, Any]) -> dict[str, Any]:
    """Pasang limit pembuka di semua level armed. Transisi -> RUNNING bila minimal satu berhasil."""
    symbol = state["symbol"]
    try:
        ex.set_leverage(int(_cfg("LEVERAGE", 10)), symbol, params={"uta": True, "marginMode": "crossed"})
    except Exception as exc:  # leverage sudah sesuai / belum didukung demo: jangan hentikan sesi
        gs.log_event("set_leverage_gagal", err=f"{type(exc).__name__}: {exc}")

    notional = float(state["meta"].get("notional_per_level") or 0)
    placed, errors = 0, []
    for lv in state["levels"]:
        if not lv.get("armed") or lv["status"] not in (gs.LV_EMPTY, gs.LV_CANCELLED):
            continue
        price, amount = _round(ex, symbol, float(lv["price"]), size_per_level(notional, float(lv["price"])))
        if amount <= 0:
            errors.append(f"level{lv['index']}: amount 0 (notional {notional})")
            continue
        oid = _new_oid()
        try:
            order = _place_limit(ex, symbol, lv["side"], price, amount, oid, lv["leg"], reduce_only=False)
            lv.update(status=gs.LV_OPEN, order_id=order.get("id"),
                      client_oid=order.get("clientOrderId") or oid, amount=amount)
            placed += 1
        except Exception as exc:
            errors.append(f"level{lv['index']}: {exc}")
    state["meta"]["last_place_errors"] = errors[-10:]
    for e in errors[-3:]:
        gs.log_event("place_gagal", err=e)
    if placed > 0:
        gs.set_status(state, gs.ST_RUNNING)
        gs.log_event("grid_start", symbol=symbol, mode=state["mode"], placed=placed, gagal=len(errors))
    else:
        gs.set_status(state, gs.ST_ERROR, "tidak ada order grid yang berhasil dipasang: " + "; ".join(errors[-2:]))
    return state


# ------------------------------------------------------------------ rekonsiliasi
def _our_open_orders(ex: Any, symbol: str) -> list[dict[str, Any]]:
    """Open order di exchange. TIDAK menelan error: kegagalan fetch tidak boleh dianggap 'semua terisi'."""
    return list(ex.fetch_open_orders(symbol, params={"uta": True}) or [])


def _coid(o: dict[str, Any]) -> str:
    return str(o.get("clientOrderId") or (o.get("info") or {}).get("clientOid") or "")


def _apply_fill(state: dict[str, Any], lv: dict[str, Any], filled: float, last_note: str = "") -> None:
    amt = float(filled or lv.get("amount") or 0)
    lv["status"], lv["filled_size"] = gs.LV_FILLED, amt
    sign = 1.0 if lv["side"] == "buy" else -1.0
    state["inventory_base"] = round(float(state.get("inventory_base") or 0) + sign * amt, 10)
    state["cycle_count"] = int(state.get("cycle_count") or 0) + 1
    if lv.get("role") == "close" and lv.get("entry_price"):
        entry, exit_ = float(lv["entry_price"]), float(lv["price"])
        gross = (exit_ - entry) * amt if lv["leg"] == "long" else (entry - exit_) * amt
        fee = (entry + exit_) * amt * float(_cfg("DEMO_MAKER_FEE_BPS", 6)) / 1e4
        state["realized_pnl_usdt"] = round(float(state.get("realized_pnl_usdt") or 0) + gross - fee, 6)
        gs.log_event("cycle_selesai", level=lv["index"], leg=lv["leg"], pnl=round(gross - fee, 6),
                     total=state["realized_pnl_usdt"])
    else:
        gs.log_event("fill", level=lv["index"], side=lv["side"], price=lv["price"], amt=amt)


def reconcile(ex: Any, state: dict[str, Any]) -> dict[str, Any]:
    """Deteksi fill dengan VERIFIKASI: order hilang dari open-orders -> fetch_order untuk status sebenarnya."""
    if state.get("status") != gs.ST_RUNNING:
        return state
    symbol = state["symbol"]
    on_exchange = _our_open_orders(ex, symbol)  # exception sengaja dibiarkan naik ke step()
    ids = {str(o.get("id")) for o in on_exchange if o.get("id")} | {_coid(o) for o in on_exchange if _coid(o)}
    for lv in state["levels"]:
        if lv.get("status") != gs.LV_OPEN:
            continue
        oid, cid = str(lv.get("order_id") or ""), str(lv.get("client_oid") or "")
        if (oid and oid in ids) or (cid and cid in ids):
            lv["missing_count"] = 0
            continue
        try:
            o = ex.fetch_order(oid, symbol, params={"uta": True})
        except Exception as exc:
            lv["missing_count"] = int(lv.get("missing_count") or 0) + 1
            gs.log_event("verifikasi_gagal", level=lv["index"], oid=oid, n=lv["missing_count"],
                         err=f"{type(exc).__name__}: {exc}")
            continue  # jangan tebak: biarkan OPEN dan coba lagi step berikutnya
        st = str(o.get("status") or "").lower()
        filled = float(o.get("filled") or 0)
        if st == "closed" or (filled > 0 and st != "open"):
            _apply_fill(state, lv, filled or float(lv.get("amount") or 0))
        elif st in ("canceled", "cancelled", "expired", "rejected"):
            gs.log_event("order_dibatalkan_exchange", level=lv["index"], oid=oid, status=st)
            lv.update(status=gs.LV_EMPTY, order_id=None, client_oid=None)
            if lv.get("role") == "open":
                lv.update(side=lv.get("open_side", lv["side"]), leg=lv.get("open_leg", lv["leg"]))
        # st == "open": belum terlihat di list open-orders (jeda indeks) -> biarkan
    return state


def place_pair_orders(ex: Any, state: dict[str, Any], last_price: float) -> dict[str, Any]:
    """Level FILLED -> pasang order pasangan. Gagal = dicoba lagi tiap step (tidak pernah 'dianggap beres')."""
    if state.get("status") != gs.ST_RUNNING:
        return state
    symbol = state["symbol"]
    by_index = {int(lv["index"]): lv for lv in state["levels"]}
    errors: list[str] = []

    # order CLOSE diproses lebih dulu: membebaskan garis yang ditunggu order OPEN (hindari deadlock dua garis)
    for lv in sorted(state["levels"], key=lambda x: x.get("role") != "close"):
        if lv.get("status") != gs.LV_FILLED:
            continue
        idx = int(lv["index"])
        if lv["role"] == "close" and lv.get("pair_of") is not None:
            origin = by_index.get(lv["pair_of"])
            if origin is not None and origin.get("status") in (gs.LV_OPEN, gs.LV_FILLED):
                # garis asal sudah punya order/posisi sendiri: jangan buka dobel, cukup bebaskan garis ini
                lv["status"], lv["role"], lv["pair_of"], lv["waiting"] = gs.LV_EMPTY, "open", None, False
                lv["side"], lv["leg"] = lv.get("open_side", lv["side"]), lv.get("open_leg", lv["leg"])
                continue
        if lv["role"] == "open":
            target = by_index.get(idx + 1 if lv["side"] == "buy" else idx - 1)
            new_role, reduce = "close", True
        else:  # close terisi -> buka lagi di garis asal
            target = by_index.get(lv["pair_of"]) if lv.get("pair_of") is not None else None
            new_role, reduce = "open", False
        pair_side = "sell" if lv["side"] == "buy" else "buy"

        if target is None:  # ujung grid: tidak ada garis pasangan
            if lv["role"] == "open":
                gs.log_event("tanpa_pasangan", level=idx, catatan="posisi ditahan; ditutup saat stop/range-break")
            lv["status"], lv["role"] = gs.LV_EMPTY, "open"
            lv["side"], lv["leg"] = lv.get("open_side", lv["side"]), lv.get("open_leg", lv["leg"])
            continue
        if target.get("status") in (gs.LV_OPEN, gs.LV_FILLED):
            continue  # garis pasangan sedang dipakai; coba lagi step berikutnya

        price = float(target["price"])
        amount = float(lv.get("filled_size") or lv.get("amount") or 0)
        if new_role == "open":  # buka ulang memakai ukuran notional per level
            amount = size_per_level(float(state["meta"].get("notional_per_level") or 0), price) or amount
        price, amount = _round(ex, symbol, price, amount)
        crossed = (pair_side == "sell" and price <= last_price) or (pair_side == "buy" and price >= last_price)
        if new_role == "open" and crossed:
            lv["waiting"] = True  # harga sudah melewati garis pembuka: tunggu harga kembali, bukan error
            continue
        lv["waiting"] = False
        oid = _new_oid()
        try:
            order = _place_limit(ex, symbol, pair_side, price, amount, oid, lv["leg"],
                                 reduce_only=reduce, post_only=not (reduce and crossed))
        except Exception as exc:
            errors.append(f"pair{idx}: {exc}")
            continue
        t_side = pair_side if new_role == "close" else target.get("open_side", pair_side)
        t_leg = lv["leg"] if new_role == "close" else target.get("open_leg", lv["leg"])
        target.update(
            status=gs.LV_OPEN, side=t_side, role=new_role, leg=t_leg,
            order_id=order.get("id"), client_oid=order.get("clientOrderId") or oid, amount=amount,
            pair_of=idx if new_role == "close" else None,
            entry_price=float(lv["price"]) if new_role == "close" else None, blocked_by=None,
        )
        if new_role == "close":
            lv["blocked_by"] = int(target["index"])  # garis ini menunggu close-nya terisi
        lv["status"], lv["order_id"], lv["client_oid"] = gs.LV_EMPTY, None, None
        lv["role"], lv["side"], lv["leg"] = "open", lv.get("open_side", lv["side"]), lv.get("open_leg", lv["leg"])

    state["meta"]["last_pair_errors"] = errors[-10:]
    for e in errors[-3:]:
        gs.log_event("pair_gagal", err=e)
    return state


def replace_missing_open_orders(ex: Any, state: dict[str, Any], last_price: float) -> dict[str, Any]:
    """Level armed yang kosong (order ditolak/dibatalkan, belum blocked) dipasang ulang bila sisi harganya benar."""
    if state.get("status") != gs.ST_RUNNING:
        return state
    symbol = state["symbol"]
    notional = float(state["meta"].get("notional_per_level") or 0)
    for lv in state["levels"]:
        if not lv.get("armed") or lv["status"] != gs.LV_EMPTY or lv.get("blocked_by") is not None:
            continue
        side_ok = (lv["side"] == "buy" and lv["price"] < last_price) or (lv["side"] == "sell" and lv["price"] > last_price)
        if not side_ok:
            continue
        price, amount = _round(ex, symbol, float(lv["price"]), size_per_level(notional, float(lv["price"])))
        oid = _new_oid()
        try:
            order = _place_limit(ex, symbol, lv["side"], price, amount, oid, lv["leg"], reduce_only=False)
            lv.update(status=gs.LV_OPEN, order_id=order.get("id"),
                      client_oid=order.get("clientOrderId") or oid, amount=amount)
        except Exception as exc:
            gs.log_event("replace_gagal", level=lv["index"], err=str(exc))
    return state


# ------------------------------------------------------------------ stop / flatten / ghost
def cancel_all_grid_orders(ex: Any, state: dict[str, Any]) -> dict[str, Any]:
    symbol = state["symbol"]
    for lv in state["levels"]:
        if lv.get("status") != gs.LV_OPEN:
            continue
        try:
            if lv.get("order_id"):
                ex.cancel_order(lv["order_id"], symbol, params={"uta": True})
            lv.update(status=gs.LV_CANCELLED, order_id=None)
        except Exception as exc:
            state.setdefault("meta", {}).setdefault("cancel_errors", []).append(str(exc))
            gs.log_event("cancel_gagal", level=lv["index"], err=str(exc))
    sweep_ghosts(ex, state, cancel=True)  # sisa order ber-prefix grid yang tidak tercatat
    return state


def sweep_ghosts(ex: Any, state: dict[str, Any], *, cancel: bool = True) -> list[str]:
    """Order di exchange ber-prefix grid yang TIDAK ada di state = ghost. Dibatalkan bila cancel=True."""
    symbol = state["symbol"]
    known = {str(lv.get("order_id")) for lv in state["levels"] if lv.get("status") == gs.LV_OPEN and lv.get("order_id")}
    ghosts: list[str] = []
    try:
        for o in _our_open_orders(ex, symbol):
            if _coid(o).startswith(PREFIX) and str(o.get("id")) not in known:
                ghosts.append(str(o.get("id")))
                if cancel:
                    try:
                        ex.cancel_order(str(o["id"]), symbol, params={"uta": True})
                    except Exception as exc:
                        gs.log_event("ghost_cancel_gagal", oid=o.get("id"), err=str(exc))
    except Exception as exc:
        gs.log_event("ghost_sweep_gagal", err=f"{type(exc).__name__}: {exc}")
    if ghosts:
        gs.log_event("ghost_order", jumlah=len(ghosts), dibatalkan=cancel)
    return ghosts


def flatten_position(ex: Any, state: dict[str, Any]) -> dict[str, Any]:
    """Tutup semua posisi simbol sesi dengan market reduceOnly. Return ringkasan."""
    symbol = state["symbol"]
    closed: list[dict[str, Any]] = []
    try:
        positions = ex.fetch_positions([symbol], params={"uta": True}) or []
    except Exception as exc:
        gs.log_event("flatten_gagal", tahap="fetch_positions", err=f"{type(exc).__name__}: {exc}")
        return {"ok": False, "err": str(exc)}
    for p in positions:
        qty = float(p.get("contracts") or 0)
        if qty <= 1e-12:
            continue
        leg = str(p.get("side") or "long").lower()  # 'long' | 'short'
        side = "sell" if leg == "long" else "buy"
        params = {"uta": True, "reduceOnly": True}
        if _pos_side(leg):
            params["posSide"] = leg
        try:
            ex.create_order(symbol, "market", side, qty, None, params)
            closed.append({"leg": leg, "qty": qty})
        except Exception as exc:
            gs.log_event("flatten_gagal", leg=leg, qty=qty, err=f"{type(exc).__name__}: {exc}")
            return {"ok": False, "closed": closed, "err": str(exc)}
    if closed:
        state["inventory_base"] = 0.0
        gs.log_event("flatten", posisi=closed)
    return {"ok": True, "closed": closed}


def stop_session(ex: Any, state: dict[str, Any], reason: str, *, flatten: bool | None = None) -> dict[str, Any]:
    """Cancel semua order grid, (opsional) flatten posisi, status STOPPED."""
    state = cancel_all_grid_orders(ex, state)
    if flatten is None:
        flatten = bool(_cfg("GRID_FLATTEN_ON_BREAK", True))
    if flatten:
        state["meta"]["flatten"] = flatten_position(ex, state)
    state["meta"]["stopped_at"] = gs._now()
    state["meta"]["stop_reason"] = reason
    gs.set_status(state, gs.ST_STOPPED, reason)
    gs.log_event("grid_stop", alasan=reason, pnl=state.get("realized_pnl_usdt"), cycles=state.get("cycle_count"))
    return state


# ------------------------------------------------------------------ range break & step
def check_range_break(state: dict[str, Any], last_price: float) -> dict[str, Any]:
    lo, hi = float(state["price_low"]), float(state["price_high"])
    atr = float(state.get("meta", {}).get("atr") or 0)
    mult = float(_cfg("GRID_BREAK_ATR", 0.5))
    buf = atr * mult if (atr > 0 and mult > 0) else (hi - lo) * float(_cfg("GRID_RANGE_BREAK_PCT", 0.3)) / 100.0
    if last_price < lo - buf or last_price > hi + buf:
        gs.set_status(state, gs.ST_RANGE_BREAK, f"harga {last_price} keluar range {lo}-{hi} (buffer {buf:.4f})")
    return state


def _note_error(state: dict[str, Any], tahap: str, exc: Exception) -> None:
    n = int(state["meta"].get("consec_errors") or 0) + 1
    state["meta"]["consec_errors"] = n
    msg = f"{tahap}: {type(exc).__name__}: {exc}"
    state["last_error"] = msg
    gs.log_event("error_step", tahap=tahap, n=n, err=msg)
    if n >= int(_cfg("GRID_MAX_CONSEC_ERRORS", 5)):
        gs.set_status(state, gs.ST_ERROR, f"{n} error beruntun; terakhir {msg}")


def step(ex: Any, state: dict[str, Any], last_price: float, *, place: bool = True) -> dict[str, Any]:
    """Satu langkah Loop B."""
    status = state.get("status") or gs.ST_IDLE

    if status in (gs.ST_IDLE, gs.ST_INIT):
        if not state.get("levels"):
            raise RuntimeError("session belum di-init (levels kosong)")
        return place_initial_orders(ex, state) if place else state

    if status == gs.ST_RUNNING:
        state.setdefault("meta", {})
        try:
            state = reconcile(ex, state)
            state["meta"]["consec_errors"] = 0
        except Exception as exc:
            _note_error(state, "reconcile", exc)
            return state  # tanpa data order yang valid, jangan pasang/ubah apa pun
        if place:
            state = place_pair_orders(ex, state, last_price)
            state = replace_missing_open_orders(ex, state, last_price)
        state = check_range_break(state, last_price)
        if state.get("status") == gs.ST_RANGE_BREAK and place:
            state = stop_session(ex, state, state.get("last_error") or "range break")
        return state

    if status == gs.ST_RANGE_BREAK:
        return stop_session(ex, state, state.get("last_error") or "range break") if place else state

    return state  # paused / stopped / error: tidak melakukan apa-apa
