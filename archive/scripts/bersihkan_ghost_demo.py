#!/usr/bin/env python3
"""Bersihkan ghost order / state Demo yang memblokir entry baru.

Ghost = state bot atau order limit di exchange yang tidak punya posisi,
atau entri demo_test_state tanpa bukti di Bitget.

Tidak menyentuh Paper (state.json / paper_trades.jsonl).

Pakai:
  python bersihkan_ghost_demo.py              # hanya laporan
  python bersihkan_ghost_demo.py --cancel     # batalkan semua open order Demo
  python bersihkan_ghost_demo.py --cancel --clear-state
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import config
import demo_phase7

DEMO_STATE = Path("demo_test_state.json")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_state() -> dict:
    if not DEMO_STATE.exists():
        return {"active": {}}
    try:
        data = json.loads(DEMO_STATE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"active": {}}
    if not isinstance(data, dict):
        return {"active": {}}
    data.setdefault("active", {})
    return data


def save_state(state: dict) -> None:
    tmp = DEMO_STATE.with_name(DEMO_STATE.name + ".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, DEMO_STATE)


def main() -> int:
    parser = argparse.ArgumentParser(description="Bersihkan ghost order Demo")
    parser.add_argument(
        "--cancel",
        action="store_true",
        help="Batalkan SEMUA open order di akun Demo Bitget",
    )
    parser.add_argument(
        "--clear-state",
        action="store_true",
        help="Kosongkan demo_test_state.json active{} (setelah exchange bersih)",
    )
    args = parser.parse_args()

    print("=== BERSIHKAN GHOST DEMO ===")
    print(f"MODE={config.MODE} | DRY_RUN={config.DRY_RUN}")
    print("Paper TIDAK disentuh (state.json / paper_trades.jsonl).")

    accepted, reason = demo_phase7._demo_config_ok()
    if not accepted:
        print(f"Konfig Demo belum siap: {reason}")
        return 1

    ex = demo_phase7.build_exchange()
    ex.load_markets()

    try:
        positions = ex.fetch_positions() or []
    except Exception as exc:
        print(f"Gagal fetch_positions: {type(exc).__name__}: {exc}")
        return 1
    open_pos = []
    for row in positions:
        try:
            c = float(row.get("contracts") or 0)
        except (TypeError, ValueError):
            continue
        if c and row.get("symbol"):
            open_pos.append(row)

    try:
        orders = list(ex.fetch_open_orders() or [])
    except Exception as exc:
        print(f"Gagal fetch_open_orders: {type(exc).__name__}: {exc}")
        return 1

    print(f"\nExchange Demo: {len(open_pos)} posisi | {len(orders)} open order")
    for row in open_pos:
        print(
            f"  POS {row.get('symbol')} contracts={row.get('contracts')} "
            f"side={row.get('side')} entry={row.get('entryPrice')}"
        )
    for order in orders:
        oid = order.get("id")
        coid = order.get("clientOrderId") or (order.get("info") or {}).get("clientOid")
        print(
            f"  ORD {order.get('symbol')} id={oid} clientOid={coid} "
            f"side={order.get('side')} price={order.get('price')} "
            f"status={order.get('status')} reduceOnly={order.get('reduceOnly')}"
        )

    state = load_state()
    active = state.get("active") or {}
    print(f"\ndemo_test_state active: {len(active)} entri")
    for tid, item in active.items():
        print(
            f"  STATE {tid} {item.get('symbol')} {item.get('direction')} "
            f"entry={item.get('entry')} filled={item.get('filled')} "
            f"order_id={item.get('exchange_order_id')} "
            f"uncertain={item.get('submission_uncertain')}"
        )

    if not args.cancel and not args.clear_state:
        print("\nHanya laporan. Untuk membersihkan:")
        if orders:
            print("  python bersihkan_ghost_demo.py --cancel")
        if active and not open_pos and not orders:
            print("  python bersihkan_ghost_demo.py --clear-state")
        if orders or open_pos:
            print("  python bersihkan_ghost_demo.py --cancel --clear-state")
        print("\nCatatan: ghost di Paper (CFG pending dll) → python paper.py --status")
        print("  itu BUKAN Demo. Abaikan saat uji Demo, atau tutup manual di paper.")
        return 0

    if args.cancel:
        if not orders:
            print("\nTidak ada open order untuk dibatalkan.")
        for order in orders:
            oid = order.get("id")
            sym = order.get("symbol")
            if not oid or not sym:
                print(f"  Lewati order tanpa id/symbol: {order}")
                continue
            try:
                ex.cancel_order(str(oid), sym)
                print(f"  Cancel OK {sym} id={oid}")
            except Exception as exc:
                print(f"  Cancel GAGAL {sym} id={oid}: {type(exc).__name__}: {exc}")

        try:
            left = list(ex.fetch_open_orders() or [])
        except Exception as exc:
            print(f"Verifikasi open order gagal: {exc}")
            left = ["?"]
        print(f"Sisa open order setelah cancel: {len(left)}")
        if left and left != ["?"]:
            for order in left:
                print(f"  MASIH ADA {order.get('symbol')} id={order.get('id')}")
            print("Selesaikan sisa order di app Bitget Demo, lalu ulangi.")
            return 1

    if args.clear_state:
        try:
            left_pos = [
                r for r in (ex.fetch_positions() or [])
                if float(r.get("contracts") or 0)
            ]
            left_ord = list(ex.fetch_open_orders() or [])
        except Exception as exc:
            print(f"Cek exchange sebelum clear-state gagal: {exc}")
            return 1
        if left_pos or left_ord:
            print(
                f"clear-state ditolak: masih ada posisi={len(left_pos)} "
                f"order={len(left_ord)}. Cancel dulu."
            )
            return 1
        state["active"] = {}
        state["pipeline_ready"] = False
        state["cycle_started_at"] = None
        state["cleared_at"] = now_iso()
        save_state(state)
        print("demo_test_state.json active dikosongkan.")

    print("\nSelesai. Uji lagi:")
    print("  python uji_demo.py --once --send-demo --refresh")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
