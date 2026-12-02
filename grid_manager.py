#!/usr/bin/env python3
"""Loop A (sesi, jarang) + Loop B (engine, sering) + Loop C (kesehatan) dalam SATU proses, dua timer.

  python grid_manager.py --run --symbol BTC            # jalan terus
  python grid_manager.py --decide-only --symbol BTC    # lihat keputusan Loop A tanpa order
  python grid_manager.py --once-a                      # satu putaran Loop A saja

Loop A hanya buka / tutup sesi. Tidak mikro-manage fill (itu urusan Loop B).
"""
from __future__ import annotations

import argparse
import time
from datetime import datetime, timezone
from typing import Any

import config
import data_pasar
import demo_phase7
import grid_engine
import grid_health
import grid_state as gs

IDLE_STATES = (None, "", gs.ST_IDLE, gs.ST_STOPPED, gs.ST_ERROR, gs.ST_RANGE_BREAK)


def _age_min(iso: str | None) -> float:
    if not iso:
        return 1e9
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(iso)).total_seconds() / 60.0
    except ValueError:
        return 1e9


def decide(state: dict[str, Any], proposal: dict[str, Any]) -> tuple[str, str]:
    """Keputusan Loop A -> (aksi, alasan). Aksi: init | restart | stop | keep | idle. Fungsi murni (mudah dites)."""
    status = state.get("status")
    meta = state.get("meta") or {}

    if status in IDLE_STATES:
        if not proposal.get("ok"):
            return "idle", f"pasar belum layak: {proposal.get('alasan')}"
        cool = _age_min(meta.get("stopped_at"))
        if cool < float(config.GRID_COOLDOWN_MIN):
            return "idle", f"cooldown {cool:.0f}/{config.GRID_COOLDOWN_MIN:g} menit setelah stop"
        return "init", proposal.get("alasan", "")

    if status in (gs.ST_RUNNING, gs.ST_PAUSED, gs.ST_INIT):
        umur = _age_min(meta.get("started_at"))
        if umur < float(config.GRID_MIN_SESSION_MIN):
            return "keep", f"sesi baru {umur:.0f} menit (min {config.GRID_MIN_SESSION_MIN:g})"
        if not proposal.get("ok"):
            return "stop", f"kondisi pasar tidak layak lagi: {proposal.get('alasan')}"
        if proposal.get("mode") != state.get("mode"):
            return "restart", f"mode berubah {state.get('mode')} -> {proposal.get('mode')}"
        atr0, atr1 = float(meta.get("atr") or 0), float(proposal.get("atr") or 0)
        if atr0 > 0 and abs(atr1 - atr0) / atr0 * 100.0 > float(config.GRID_ATR_CHANGE_PCT):
            return "restart", f"ATR berubah {atr0:.2f} -> {atr1:.2f}"
        return "keep", "sesi masih valid"
    return "idle", f"status {status}"


def _exchange() -> Any:
    ok, reason = demo_phase7._demo_config_ok()
    if not ok:
        raise SystemExit(f"Konfigurasi Demo ditolak: {reason}")
    ex = demo_phase7.build_exchange()
    ex.load_markets()
    return ex


def _proposal(symbol: str) -> dict[str, Any]:
    pub = data_pasar.exchange_publik()
    candles = data_pasar.ambil_candle(pub, symbol, tf=config.CANDLE_TIMEFRAME, limit=config.CANDLE_LIMIT)
    return grid_engine.proposal_sesi_dari_candle(candles)


def _min_notional(ex: Any, symbol: str, price: float) -> float:
    try:
        import bitget_orders
        v = bitget_orders.market_min_notional(ex.market(symbol), price)
        return float(v) if v else 0.0
    except Exception:
        return 0.0


def open_session(ex: Any, symbol: str, proposal: dict[str, Any], path: str) -> dict[str, Any]:
    last = float(proposal["last_price"])
    state = grid_engine.init_session(
        symbol, last, mode=proposal["mode"], price_low=proposal["price_low"], price_high=proposal["price_high"],
        grid_count=proposal.get("grid_count"), atr=proposal.get("atr"), min_exchange=_min_notional(ex, symbol, last),
    )
    state["meta"]["proposal"] = {"alasan": proposal.get("alasan"), "tren": proposal.get("label"), "atr": proposal.get("atr")}
    if state["status"] != gs.ST_ERROR:
        state = grid_engine.place_initial_orders(ex, state)
    gs.simpan(state, path)
    return state


def loop_a(ex: Any, symbol: str, path: str, *, dry: bool = False) -> dict[str, Any]:
    state = gs.muat(path)
    try:
        proposal = _proposal(symbol)
    except Exception as exc:
        gs.log_event("loop_a_data_gagal", err=f"{type(exc).__name__}: {exc}")
        return state
    action, why = decide(state, proposal)
    gs.log_event("loop_a", aksi=action, alasan=why)
    if dry or action in ("keep", "idle"):
        return state
    if action in ("stop", "restart") and state.get("status") not in IDLE_STATES:
        state = grid_engine.stop_session(ex, state, why)
        gs.simpan(state, path)
    if action in ("init", "restart"):
        if action == "restart" and proposal.get("ok"):
            state = gs.kosong()  # restart langsung: lewati cooldown karena stop disengaja
        if proposal.get("ok"):
            state = open_session(ex, symbol, proposal, path)
    return state


def loop_b_once(ex: Any, path: str, n: int) -> dict[str, Any]:
    state = gs.muat(path)
    if state.get("status") not in (gs.ST_RUNNING, gs.ST_INIT):
        return state
    symbol = state["symbol"]
    try:
        last = float((ex.fetch_ticker(symbol) or {}).get("last"))
        state = grid_engine.step(ex, state, last, place=True)
        every = max(1, int(config.GRID_HEALTH_EVERY))
        if n % every == 0 and state.get("status") == gs.ST_RUNNING:
            state = grid_health.check(ex, state)
    except Exception as exc:
        grid_engine._note_error(state, "loop_b", exc)
    gs.simpan(state, path)
    return state


def main() -> int:
    p = argparse.ArgumentParser(description="Bot-Tree Grid Manager (Loop A + B + C)")
    p.add_argument("--state", default=gs.DEFAULT_PATH)
    p.add_argument("--symbol", default=None)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--run", action="store_true")
    g.add_argument("--once-a", action="store_true")
    g.add_argument("--decide-only", action="store_true")
    g.add_argument("--status", action="store_true")
    g.add_argument("--stop", action="store_true", help="cancel order grid + tutup posisi + stop sesi")
    p.add_argument("--interval-a", type=int, default=None, help="detik; default GRID_SESSION_INTERVAL_SEC")
    p.add_argument("--interval-b", type=int, default=None, help="detik; default GRID_LOOP_INTERVAL_SEC")
    a = p.parse_args()

    symbol = demo_phase7.ccxt_symbol(a.symbol or config.GRID_SESSION_SYMBOL)
    if a.status:
        st = gs.muat(a.state)
        print(gs.ringkasan(st))
        print("health:", (st.get("meta") or {}).get("health"))
        return 0
    if a.stop:
        st = gs.muat(a.state)
        if not st.get("symbol"):
            print("Tidak ada sesi.")
            return 0
        st = grid_engine.stop_session(_exchange(), st, "stop manual", flatten=True)
        gs.simpan(st, a.state)
        print(gs.ringkasan(st))
        return 0
    if a.decide_only:
        state = gs.muat(a.state)
        act, why = decide(state, _proposal(symbol))
        print(f"keputusan Loop A: {act} | {why}")
        return 0

    ex = _exchange()
    if a.once_a:
        loop_a(ex, symbol, a.state)
        return 0

    ia = max(60, a.interval_a or config.GRID_SESSION_INTERVAL_SEC)
    ib = max(5, a.interval_b or config.GRID_LOOP_INTERVAL_SEC)
    print(f"Grid manager {symbol}: Loop A tiap {ia}s, Loop B tiap {ib}s. Ctrl+C = berhenti (order tetap di exchange).")
    next_a, n = 0.0, 0
    try:
        while True:
            now = time.time()
            if now >= next_a:
                loop_a(ex, symbol, a.state)
                next_a = now + ia
            n += 1
            st = loop_b_once(ex, a.state, n)
            if st.get("status") == gs.ST_RUNNING:
                print(gs.ringkasan(st))
            elif st.get("status") == gs.ST_ERROR:  # bersihkan dulu, Loop A yang memutuskan init ulang
                st = grid_engine.stop_session(ex, st, st.get("last_error") or "error")
                gs.simpan(st, a.state)
            time.sleep(ib)
    except KeyboardInterrupt:
        print("\nManager dihentikan operator. Order grid MASIH ada di exchange; pakai: python grid_manager.py --stop")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
