"""hybrid_exec.py - adapter tunggal hybrid_runner -> infrastruktur NYATA repo.

Menggantikan tebakan nama fungsi (get_client / get_candles / place_order) di hybrid_runner lama:
  config        -> mode, leverage, modal, batas harian, fee
  data_pasar    -> candle publik
  demo_phase7   -> exchange Demo UTA + guard konfigurasi (MODE=demo, DEMO_CONFIRM, DRY_RUN off)
  bitget_orders -> resolve simbol, cek swap, minimum notional
  trade_costs   -> fee + biaya order book untuk cek untung-bersih
  risk          -> hard cap notional
"""
from __future__ import annotations

from typing import Any

import pandas as pd

import bitget_orders
import config
import data_pasar
import demo_phase7
import grid_engine
import risk
import trade_costs


def norm_symbol(name: str) -> str:
    """'BTC' / 'BTCUSDT' / 'BTC/USDT:USDT' -> 'BTC/USDT:USDT'."""
    s = name.strip().upper()
    if "/" in s:
        return s
    base = s[:-4] if s.endswith("USDT") and len(s) > 4 else s
    return f"{base}/USDT:USDT"


def public_exchange() -> Any:
    return data_pasar.exchange_publik()


def trade_exchange() -> Any:
    """Exchange Demo terautentikasi. Menolak bila konfigurasi Demo belum lengkap."""
    ok, reason = demo_phase7._demo_config_ok()
    if not ok:
        raise SystemExit(f"Konfigurasi Demo ditolak: {reason}")
    ex = demo_phase7.build_exchange()
    ex.load_markets()
    return ex


def closed_candles(pub: Any, symbol: str, tf: str, limit: int) -> list[dict]:
    """Candle TERTUTUP saja (candle terakhir yang masih berjalan dibuang)."""
    return data_pasar.ambil_candle(pub, symbol, tf=tf, limit=limit)[:-1]


def to_df(c: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(c).rename(columns={"t": "ts", "o": "open", "h": "high", "l": "low", "c": "close", "v": "vol"})
    df["ts"] = pd.to_datetime(df["ts"].astype("int64"), unit="ms")
    return df


def equity_usdt(ex: Any | None, fallback: float | None = None) -> float:
    if ex is None:
        return float(fallback if fallback is not None else config.MODAL_USDT)
    try:
        bal = ex.fetch_balance({"uta": True})
        usdt = bal.get("USDT") or {}
        total = usdt.get("total")
        if total is None:
            total = float(usdt.get("free") or 0) + float(usdt.get("used") or 0)
        return float(total)
    except Exception as exc:
        print(f"[exec] WARN equity gagal ({type(exc).__name__}: {exc}); pakai fallback")
        return float(fallback if fallback is not None else config.MODAL_USDT)


def check_symbol(ex: Any, symbol: str) -> str:
    """Pastikan simbol adalah market swap USDT-M yang aktif. Return simbol ccxt final."""
    key, market, why = bitget_orders.resolve_symbol_market(ex, symbol)
    if not key:
        raise SystemExit(f"Simbol ditolak: {why}")
    ok, kind = bitget_orders.is_swap_future_market(market)
    if not ok:
        raise SystemExit(f"Simbol ditolak: {kind}")
    return key


def size_trend_qty(ex: Any, symbol: str, qty: float, price: float, equity: float) -> tuple[float, str]:
    """Bulatkan qty ke presisi bursa, tegakkan minimum notional (bitget_orders) dan hard cap (risk).
    Return (qty, '') bila valid, (0, alasan) bila ditolak. Tidak pernah menaikkan eksposur melewati cap."""
    if qty <= 0 or price <= 0:
        return 0.0, "qty/harga tidak valid"
    cap = risk.hard_cap_notional(min(equity, float(config.MODAL_USDT)) if equity > 0 else None)
    qty = min(qty, cap / price)
    try:
        qty = float(ex.amount_to_precision(symbol, qty))
    except Exception:
        pass
    min_n = bitget_orders.market_min_notional(ex.market(symbol), price)
    floor = max(float(min_n or 0), float(config.DEMO_MIN_NOTIONAL_USDT))
    if qty * price < floor:
        return 0.0, f"notional {qty * price:.2f} < minimum {floor:.2f} USDT (modal/risk terlalu kecil)"
    return qty, ""


def trend_cost_ok(ex: Any, symbol: str, side: str, price: float, atr: float, qty: float) -> tuple[bool, str]:
    """Target minimal trend = 1 ATR. Harus untung bersih >= DEMO_MIN_NET_BPS setelah fee taker + biaya order book."""
    try:
        book = ex.fetch_order_book(symbol, 20)
        m = trade_costs.order_book_metrics(
            book, price * qty, float(ex.market(symbol).get("contractSize") or 1),
            int(ex.milliseconds()) + int(demo_phase7.selisih_jam_server_ms(ex)),
            float(config.DEMO_BOOK_MAX_AGE_SECONDS), float(config.DEMO_MIN_BOOK_DEPTH_MULTIPLE),
            float(config.DEMO_BOOK_FUTURE_TOLERANCE_SECONDS),
        )
        if m["spread_bps"] > float(config.DEMO_MAX_SPREAD_BPS):
            return False, f"spread {m['spread_bps']:.1f} bps > {config.DEMO_MAX_SPREAD_BPS:g}"
        book_cost = m["estimated_round_trip_book_cost_bps"]
    except Exception as exc:
        return False, f"order book tidak valid: {type(exc).__name__}: {exc}"
    tp = price + atr if side == "long" else price - atr
    _, net = trade_costs.estimated_net_bps(
        "LONG" if side == "long" else "SHORT", price, tp,
        float(config.DEMO_TAKER_FEE_BPS), float(config.DEMO_TAKER_FEE_BPS), book_cost, 0.0,
    )
    if net < float(config.DEMO_MIN_NET_BPS):
        return False, f"net {net:.1f} bps < minimum {config.DEMO_MIN_NET_BPS:g} bps"
    return True, f"net {net:.1f} bps"


def place_market(ex: Any, symbol: str, side: str, leg: str, qty: float, *, reduce_only: bool) -> dict[str, Any]:
    """Market order (UTA). leg = 'long' | 'short' = sisi POSISI (bukan sisi order)."""
    params: dict[str, Any] = {"uta": True, "reduceOnly": reduce_only}
    pos = grid_engine._pos_side(leg)
    if pos:
        params["posSide"] = pos
    return ex.create_order(symbol, "market", side, qty, None, params)
