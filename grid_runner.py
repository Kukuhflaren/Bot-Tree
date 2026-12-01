#!/usr/bin/env python3
"""Runner State Machine Grid (Demo Bitget).

Contoh:
  python grid_runner.py --symbol BTC --init
  python grid_runner.py --once
  python grid_runner.py --loop --interval 30
  python grid_runner.py --status
  python grid_runner.py --stop
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any

import ccxt

import config
import demo_phase7
import grid_engine
import grid_state as gs


def _exchange() -> Any:
    ok, reason = demo_phase7._demo_config_ok()
    if not ok:
        raise SystemExit(f"Konfigurasi Demo ditolak: {reason}")
    ex = demo_phase7.build_exchange()
    ex.load_markets()
    return ex


def _last_price(ex: Any, symbol: str) -> float:
    t = ex.fetch_ticker(symbol)
    for k in ("last", "close", "bid", "ask"):
        v = t.get(k)
        if v is not None:
            return float(v)
    raise RuntimeError("harga ticker tidak tersedia")


def cmd_init(args: argparse.Namespace) -> int:
    ex = _exchange()
    symbol = demo_phase7.ccxt_symbol(args.symbol or getattr(config, "GRID_SESSION_SYMBOL", "BTC"))
    last = _last_price(ex, symbol)
    atr = None
    if args.atr:
        atr = float(args.atr)
    state = grid_engine.init_session(
        symbol,
        last,
        mode=args.mode,
        price_low=args.low,
        price_high=args.high,
        grid_count=args.grids,
        atr=atr,
    )
    if not args.dry_run:
        state = grid_engine.place_initial_orders(ex, state)
    gs.simpan(state, args.state)
    print(gs.ringkasan(state))
    print(json.dumps({
        "status": state.get("status"),
        "price_low": state.get("price_low"),
        "price_high": state.get("price_high"),
        "spacing": state.get("spacing"),
        "levels": len(state.get("levels") or []),
        "errors": (state.get("meta") or {}).get("last_place_errors"),
    }, indent=2, ensure_ascii=False))
    return 0 if state.get("status") == gs.ST_RUNNING else 1


def cmd_step(args: argparse.Namespace, loop: bool = False) -> int:
    path = args.state
    state = gs.muat(path)
    if state.get("status") in (gs.ST_IDLE, None) or not state.get("symbol"):
        print("Tidak ada sesi grid aktif. Jalankan --init dulu.")
        return 1
    ex = _exchange()
    symbol = state["symbol"]

    def one() -> dict[str, Any]:
        last = _last_price(ex, symbol)
        st = gs.muat(path)
        st = grid_engine.step(ex, st, last, place=not args.dry_run)
        gs.simpan(st, path)
        print(gs.ringkasan(st))
        if st.get("last_error"):
            print("last_error:", st["last_error"])
        return st

    if not loop:
        st = one()
        return 0 if st.get("status") in (gs.ST_RUNNING, gs.ST_STOPPED, gs.ST_PAUSED) else 1

    interval = max(5, int(args.interval or getattr(config, "GRID_LOOP_INTERVAL_SEC", 30)))
    print(f"Loop grid setiap {interval}s. Ctrl+C untuk berhenti (order di exchange tetap).")
    try:
        while True:
            st = one()
            if st.get("status") in (gs.ST_STOPPED, gs.ST_ERROR):
                print("Sesi berhenti:", st.get("status"), st.get("last_error"))
                return 0 if st.get("status") == gs.ST_STOPPED else 1
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nLoop dihentikan operator.")
        return 0


def cmd_status(args: argparse.Namespace) -> int:
    state = gs.muat(args.state)
    print(gs.ringkasan(state))
    levels = state.get("levels") or []
    for lv in levels[:30]:
        print(
            f"  [{lv.get('index'):2}] {lv.get('side'):4} "
            f"{lv.get('price')}  {lv.get('status'):10} "
            f"oid={lv.get('order_id') or '-'}"
        )
    if len(levels) > 30:
        print(f"  ... {len(levels) - 30} level lagi")
    return 0


def cmd_stop(args: argparse.Namespace) -> int:
    state = gs.muat(args.state)
    if not state.get("symbol"):
        print("Tidak ada sesi.")
        return 0
    ex = _exchange()
    state = grid_engine.cancel_all_grid_orders(ex, state)
    gs.set_status(state, gs.ST_STOPPED, "stop manual")
    gs.simpan(state, args.state)
    print(gs.ringkasan(state))
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="Bot-Tree Grid State Machine (Demo)")
    p.add_argument("--state", default=gs.DEFAULT_PATH, help="path grid_session.json")
    p.add_argument("--dry-run", action="store_true", help="tidak kirim order ke exchange")
    sub = p.add_mutually_exclusive_group(required=True)
    sub.add_argument("--init", action="store_true", help="buat sesi + pasang order awal")
    sub.add_argument("--once", action="store_true", help="satu langkah reconcile/pair")
    sub.add_argument("--loop", action="store_true", help="loop state machine")
    sub.add_argument("--status", action="store_true")
    sub.add_argument("--stop", action="store_true", help="cancel order grid + stop sesi")

    p.add_argument("--symbol", default=None)
    p.add_argument("--mode", choices=("neutral", "long", "short"), default=None)
    p.add_argument("--low", type=float, default=None)
    p.add_argument("--high", type=float, default=None)
    p.add_argument("--grids", type=int, default=None)
    p.add_argument("--atr", type=float, default=None)
    p.add_argument("--interval", type=int, default=None)

    args = p.parse_args()
    if args.init:
        return cmd_init(args)
    if args.once:
        return cmd_step(args, loop=False)
    if args.loop:
        return cmd_step(args, loop=True)
    if args.status:
        return cmd_status(args)
    if args.stop:
        return cmd_stop(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
