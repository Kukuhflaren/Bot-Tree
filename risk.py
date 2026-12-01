"""Fase A: modul risk terpusat.

Semua keputusan "boleh order baru?" dan "berapa besar posisi?" lewat sini.
Tidak memanggil exchange. State dibaca dari dict / file state.json nanti.
"""
from __future__ import annotations

from typing import Any

import config


def margin_per_setup(modal_usdt: float | None = None) -> float:
    """Margin (USDT) yang dialokasikan untuk satu setup = RISK_PER_SETUP_PCT% dari modal."""
    modal = config.MODAL_USDT if modal_usdt is None else modal_usdt
    return max(0.0, modal * (config.RISK_PER_SETUP_PCT / 100.0))


def notional_per_setup(modal_usdt: float | None = None) -> float:
    """Notional ≈ margin × leverage (ukuran eksposur di pasar)."""
    return margin_per_setup(modal_usdt) * config.LEVERAGE


def hard_cap_notional(modal_usdt: float | None = None) -> float:
    """Batas atas notional = DEMO_NOTIONAL_CAP_PCT% dari (modal × leverage)."""
    modal = config.MODAL_USDT if modal_usdt is None else modal_usdt
    pct = float(getattr(config, "DEMO_NOTIONAL_CAP_PCT", 50) or 50)
    pct = max(1.0, min(100.0, pct))
    return max(0.0, modal * config.LEVERAGE * (pct / 100.0))


def adjust_notional_for_exchange_min(
    requested_notional: float,
    min_notional: float | None,
    *,
    modal_usdt: float | None = None,
    min_mult: float | None = None,
) -> dict[str, Any]:
    """Naikkan notional agar memenuhi minimum bursa, tanpa melebihi hard cap.

    adjusted = max(requested, min_notional × min_mult)
    jika adjusted > hard_cap → ok=False (jangan kirim order).
    """
    mult = float(min_mult if min_mult is not None else getattr(config, "DEMO_NOTIONAL_MIN_MULT", 1.2))
    mult = max(1.0, mult)
    req = max(0.0, float(requested_notional))
    cap = hard_cap_notional(modal_usdt)
    min_n = float(min_notional) if min_notional is not None else 0.0
    bot_floor = float(getattr(config, "DEMO_MIN_NOTIONAL_USDT", 10) or 0)
    min_n = max(min_n, bot_floor)  # minimum bot (default 10 USDT) atau min bursa, ambil yang lebih besar
    target = req
    bumped = False
    if min_n > 0:
        need = min_n * mult
        if target < need:
            target = need
            bumped = True
    ok = target > 0 and target <= cap + 1e-9
    return {
        "ok": ok,
        "requested": round(req, 6),
        "min_notional": round(min_n, 6),
        "min_mult": mult,
        "adjusted": round(target, 6),
        "bumped": bumped,
        "hard_cap": round(cap, 6),
        "reason": (
            "ok"
            if ok
            else (
                f"notional {target:.4f} USDT melebihi hard cap {cap:.4f} USDT "
                f"(DEMO_NOTIONAL_CAP_PCT / naikkan modal atau risk)"
                if target > cap
                else "notional tidak valid"
            )
        ),
    }


def ringkasan_size(modal_usdt: float | None = None) -> dict[str, float]:
    modal = config.MODAL_USDT if modal_usdt is None else modal_usdt
    margin = margin_per_setup(modal)
    notional = margin * config.LEVERAGE
    return {
        "modal_usdt": modal,
        "risk_pct": config.RISK_PER_SETUP_PCT,
        "margin_usdt": round(margin, 4),
        "leverage": config.LEVERAGE,
        "notional_usdt": round(notional, 4),
        "hard_cap_notional": round(hard_cap_notional(modal), 4),
    }


def boleh_order_baru(state: dict[str, Any] | None = None) -> tuple[bool, str]:
    """Cek pengaman sebelum membuka posisi baru.

    state opsional, bentuk minimal:
      {
        "open_tokens": ["BTC", ...],          # token yang masih terbuka
        "daily_pnl_usdt": -0.5,               # PnL hari ini (negatif = rugi)
        "consecutive_losses": 2,
      }
    """
    state = state or {}

    if config.KILL_SWITCH:
        return False, "KILL_SWITCH aktif"

    if config.DRY_RUN is False and config.MODE == "live":
        # Pengingat: live + dry_run off tetap harus lolos cek di bawah
        pass

    open_tokens = state.get("open_tokens") or []
    if len(open_tokens) >= config.MAX_OPEN_TOKENS:
        return False, f"Sudah {len(open_tokens)} token terbuka (maks {config.MAX_OPEN_TOKENS})"

    daily = float(state.get("daily_pnl_usdt") or 0.0)
    if daily <= -abs(config.MAX_DAILY_LOSS_USDT):
        return False, f"Rugi harian {daily:.2f} USDT menyentuh batas -{config.MAX_DAILY_LOSS_USDT}"

    consec = int(state.get("consecutive_losses") or 0)
    if consec >= config.MAX_CONSECUTIVE_LOSSES:
        return False, f"Rugi beruntun {consec} (maks {config.MAX_CONSECUTIVE_LOSSES})"

    return True, "ok"


def validasi_geometri_risk(risk_atr: float | None, rr: float | None) -> tuple[bool, str]:
    """Cek risk_atr dan RR satu titik grid (dipakai mesin sinyal / paper)."""
    if rr is None or rr < config.RR_MIN:
        return False, f"RR {rr} < min {config.RR_MIN}"
    if risk_atr is None:
        return False, "risk_atr tidak tersedia"
    if risk_atr < config.RISK_ATR_MIN:
        return False, f"risk_atr {risk_atr:.2f} < min {config.RISK_ATR_MIN}"
    if risk_atr > config.RISK_ATR_MAX:
        return False, f"risk_atr {risk_atr:.2f} > max {config.RISK_ATR_MAX}"
    return True, "ok"
