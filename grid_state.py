"""Persistensi sesi Grid State Machine.

File default: grid_session.json
Tidak bercampur dengan demo_test_state.json (entry sinyal lama).
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

DEFAULT_PATH = "grid_session.json"
LOG_PATH = "grid_log.jsonl"

# status sesi
ST_IDLE = "idle"
ST_INIT = "init"
ST_RUNNING = "running"
ST_PAUSED = "paused"
ST_RANGE_BREAK = "range_break"
ST_STOPPED = "stopped"
ST_ERROR = "error"

# status per level
LV_EMPTY = "empty"       # belum ada order
LV_OPEN = "open"         # limit di buku
LV_FILLED = "filled"     # baru terisi, menunggu pasangan
LV_CANCELLED = "cancelled"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def kosong(
    symbol: str = "",
    mode: str = "neutral",
    price_low: float = 0.0,
    price_high: float = 0.0,
    grid_count: int = 10,
) -> dict[str, Any]:
    return {
        "version": 1,
        "status": ST_IDLE,
        "symbol": symbol,
        "mode": mode,  # neutral | long | short
        "price_low": float(price_low),
        "price_high": float(price_high),
        "grid_count": int(grid_count),
        "spacing": 0.0,
        "mid": 0.0,
        "levels": [],  # list[dict]
        "inventory_base": 0.0,  # posisi net (base coin)
        "realized_pnl_usdt": 0.0,
        "cycle_count": 0,
        "last_error": "",
        "created_at": _now(),
        "updated_at": _now(),
        "meta": {},
    }


def muat(path: str = DEFAULT_PATH) -> dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return kosong()
        return data
    except FileNotFoundError:
        return kosong()
    except json.JSONDecodeError:
        return kosong()


def simpan(state: dict[str, Any], path: str = DEFAULT_PATH) -> None:
    state["updated_at"] = _now()
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def set_status(state: dict[str, Any], status: str, error: str = "") -> None:
    state["status"] = status
    if error:
        state["last_error"] = error
    elif status != ST_ERROR:
        state["last_error"] = state.get("last_error") or ""


def ringkasan(state: dict[str, Any]) -> str:
    levels = state.get("levels") or []
    open_n = sum(1 for lv in levels if lv.get("status") == LV_OPEN)
    filled_n = sum(1 for lv in levels if lv.get("status") == LV_FILLED)
    return (
        f"grid[{state.get('status')}] {state.get('symbol')} mode={state.get('mode')} "
        f"range={state.get('price_low')}-{state.get('price_high')} "
        f"levels={len(levels)} open={open_n} filled_pending={filled_n} "
        f"inv={state.get('inventory_base')} pnl={state.get('realized_pnl_usdt')} "
        f"cycles={state.get('cycle_count')}"
    )


def log_event(event: str, **data: Any) -> None:
    """Catat satu kejadian ke grid_log.jsonl + cetak ringkas. Tidak boleh pernah melempar error."""
    row = {"ts": _now(), "event": event, **data}
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass
    ringkas = " ".join(f"{k}={v}" for k, v in data.items())
    print(f"[{row['ts'][11:19]}] {event} {ringkas}"[:300])
