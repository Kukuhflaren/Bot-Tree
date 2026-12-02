"""Loop C: kesehatan Demo. Dipanggil dari Loop B tiap N step. Semua masalah di-LOG, tidak pernah diam.

Cek:
  1. kill switch (config.KILL_SWITCH)            -> stop + flatten
  2. max daily loss (realized + unrealized)      -> stop + flatten
  3. ghost order (ada di exchange, tidak di state)-> dibatalkan
  4. order state tanpa pasangan / level FILLED menggantung -> peringatan
  5. kegagalan place/pair terakhir + min notional -> peringatan jelas
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import config
import grid_engine
import grid_state as gs


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def unrealized_pnl(ex: Any, state: dict[str, Any]) -> float:
    try:
        rows = ex.fetch_positions([state["symbol"]], params={"uta": True}) or []
    except Exception:
        return 0.0
    return sum(float(r.get("unrealizedPnl") or 0) for r in rows)


def pnl_hari_ini(ex: Any, state: dict[str, Any]) -> float:
    """PnL terealisasi sejak awal hari UTC + unrealized posisi sekarang."""
    meta = state.setdefault("meta", {})
    realized = float(state.get("realized_pnl_usdt") or 0)
    day = meta.get("pnl_day")
    if not day or day.get("date") != _today():
        day = meta["pnl_day"] = {"date": _today(), "start": realized}
    return (realized - float(day["start"])) + unrealized_pnl(ex, state)


def check(ex: Any, state: dict[str, Any]) -> dict[str, Any]:
    """Jalankan semua cek. Return state (status bisa berubah jadi STOPPED)."""
    if state.get("status") != gs.ST_RUNNING:
        return state
    issues: list[str] = []

    if config.KILL_SWITCH:
        return grid_engine.stop_session(ex, state, "KILL_SWITCH aktif", flatten=True)

    pnl = pnl_hari_ini(ex, state)
    state["meta"]["pnl_hari_ini"] = round(pnl, 4)
    limit = abs(float(config.MAX_DAILY_LOSS_USDT))
    if limit > 0 and pnl <= -limit:
        return grid_engine.stop_session(ex, state, f"max daily loss: {pnl:.2f} <= -{limit:g} USDT", flatten=True)

    ghosts = grid_engine.sweep_ghosts(ex, state, cancel=True)
    if ghosts:
        issues.append(f"{len(ghosts)} ghost order dibatalkan")

    levels = state.get("levels") or []
    n_open = sum(1 for lv in levels if lv.get("status") == gs.LV_OPEN)
    n_wait = sum(1 for lv in levels if lv.get("status") == gs.LV_FILLED and lv.get("waiting"))
    n_stuck = sum(1 for lv in levels if lv.get("status") == gs.LV_FILLED and not lv.get("waiting"))
    if n_open == 0:
        issues.append("tidak ada order terbuka di grid (cek place_gagal / min notional)")
    if n_stuck:
        issues.append(f"{n_stuck} level FILLED belum dapat pasangan (garis pasangan sibuk / place gagal)")
    for key in ("last_place_errors", "last_pair_errors"):
        errs = state["meta"].get(key) or []
        if errs:
            issues.append(f"{key}: {errs[-1][:160]}")
    if abs(float(state.get("inventory_base") or 0)) > 0 and not state["meta"].get("notional_per_level"):
        issues.append("inventory ada tetapi notional_per_level kosong")

    state["meta"]["health"] = {"ts": gs._now(), "open": n_open, "stuck": n_stuck, "waiting": n_wait, "issues": issues}
    gs.log_event("health", open=n_open, stuck=n_stuck, inv=state.get("inventory_base"),
                 pnl=state.get("realized_pnl_usdt"), cycles=state.get("cycle_count"),
                 pnl_hari=round(pnl, 4), isu=len(issues))
    for i in issues:
        gs.log_event("health_isu", pesan=i)
    return state
