"""
hybrid_runner.py - Runner utama hybrid: regime 4-state -> modul GRID / TREND / FLAT.

Tersambung ke infrastruktur nyata repo (lewat hybrid_exec.py):
  hybrid_engine  : klasifikasi regime + TransitionManager (EXIT instan, ENTER konfirmasi) + KillSwitch
  grid_engine / grid_manager / grid_health : GRID (sesi, Loop B per poll, Loop C kesehatan)
  trend_module   : sinyal trend + trailing stop (order via hybrid_exec / bitget UTA)
  bitget_orders  : resolve simbol, cek swap, minimum notional
  trade_costs    : fee-aware spacing grid + cek untung-bersih trend
  indikator      : ATR + range swing untuk range grid

Pemetaan:  RANGE -> GRID (neutral)   TREND_UP/DOWN -> TREND   HIGH_VOL -> FLAT

Pemakaian:
  python hybrid_runner.py --symbol BTC --once --dry-run
  python hybrid_runner.py --symbol BTC --loop --demo --interval 60
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import config
import grid_engine
import grid_health
import grid_manager
import grid_state as gs
import hybrid_exec as hx
import indikator
from hybrid_config import HYBRID, validate_all
from hybrid_engine import KillSwitch, Module, TransitionManager, classify_regimes
from trend_module import check_trend_exit, detect_trend_entry, update_trailing_stop

STATE_FILE = Path("hybrid_state.json")
GRID_PATH = gs.DEFAULT_PATH


# ------------------------------------------------------------------ state
def load_state(path: Path = STATE_FILE) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except Exception as exc:
        print(f"[state] WARN: gagal load ({exc}); mulai baru")
        return {}


def save_state(state: dict[str, Any], path: Path = STATE_FILE) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)  # atomik: crash di tengah tulis tidak merusak state


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


# ------------------------------------------------------------------ GRID
def open_grid(ex: Any, symbol: str, c: list[dict], cfg: dict, dry: bool) -> None:
    """Regime RANGE -> grid NEUTRAL. Range dari swing indikator bila ada; kalau tidak, dari parameter hybrid."""
    last = float(c[-1]["c"])
    atr = float(indikator.atr(c, int(config.ATR_PERIOD)) or 0.0)
    prop = grid_engine.proposal_sesi_dari_candle(c, grid_count=cfg["grid_levels"] * 2)
    if prop.get("ok") and prop.get("price_high", 0) > prop.get("price_low", 0):
        lo, hi, why = prop["price_low"], prop["price_high"], "range swing indikator"
    else:
        half = cfg["grid_levels"] * cfg["grid_spacing"] * last
        lo, hi, why = last - half, last + half, "range hybrid (levels x spacing)"
    proposal = {
        "ok": True, "mode": "neutral", "price_low": lo, "price_high": hi, "last_price": last, "atr": atr,
        "grid_count": cfg["grid_levels"] * 2, "label": "hybrid_range", "alasan": why,
    }
    if dry:
        print(f"  [DRY] buka grid neutral {lo:.2f}-{hi:.2f} ({why})")
        return
    st = grid_manager.open_session(ex, symbol, proposal, GRID_PATH)
    print(f"  grid dibuka: {gs.ringkasan(st)}")


def stop_grid(ex: Any, reason: str, dry: bool) -> None:
    st = gs.muat(GRID_PATH)
    if st.get("status") in grid_manager.IDLE_STATES or not st.get("symbol"):
        return
    if dry:
        print(f"  [DRY] stop grid: {reason}")
        return
    st = grid_engine.stop_session(ex, st, reason, flatten=True)
    gs.simpan(st, GRID_PATH)


def run_grid(ex: Any, symbol: str, c: list[dict], cfg: dict, n: int, dry: bool) -> None:
    """Modul GRID aktif: Loop B + Loop C tiap poll; buka ulang sesi bila sudah berhenti (cooldown)."""
    if dry:
        return
    st = grid_manager.loop_b_once(ex, GRID_PATH, n)
    status = st.get("status")
    if status == gs.ST_ERROR:
        st = grid_engine.stop_session(ex, st, st.get("last_error") or "error", flatten=True)
        gs.simpan(st, GRID_PATH)
        status = st.get("status")
    if status in grid_manager.IDLE_STATES:
        cool = grid_manager._age_min(st.get("meta", {}).get("stopped_at"))
        if cool >= float(config.GRID_COOLDOWN_MIN):
            open_grid(ex, symbol, c, cfg, dry)
        else:
            print(f"  grid berhenti; cooldown {cool:.0f}/{config.GRID_COOLDOWN_MIN:g} menit")
    elif status == gs.ST_RUNNING:
        print("  " + gs.ringkasan(st))


# ------------------------------------------------------------------ TREND
def open_trend(ex: Any, symbol: str, df: Any, regime: str, equity: float, state: dict, cfg: dict, dry: bool) -> None:
    sig = detect_trend_entry(df, regime, equity, cfg, max_leverage=cfg.get("leverage", 5), require_cross=False)
    if sig.action not in ("long", "short"):
        print(f"  trend: tidak ada entri ({sig.reason or 'EMA belum searah regime'})")
        return
    last = df.iloc[-1]
    price, atr = float(last["close"]), float(last["atr"])
    qty, why = (sig.qty, "") if dry else hx.size_trend_qty(ex, symbol, sig.qty, price, equity)
    if qty <= 0:
        print(f"  trend ditolak: {why}")
        return
    if not dry:
        ok, note = hx.trend_cost_ok(ex, symbol, sig.action, price, atr, qty)
        if not ok:
            print(f"  trend ditolak (biaya): {note}")
            return
    side = "buy" if sig.action == "long" else "sell"
    print(f"  TREND {sig.action} qty={qty:.6f} stop={sig.stop:.2f} ({sig.reason})")
    if dry:
        print("  [DRY] tidak kirim order")
    else:
        try:
            hx.place_market(ex, symbol, side, sig.action, qty, reduce_only=False)
        except Exception as exc:
            gs.log_event("trend_order_gagal", err=f"{type(exc).__name__}: {exc}")
            return
    state["trend"] = {"side": sig.action, "entry": price, "qty": qty, "stop": sig.stop, "opened_at": time.time()}


def close_trend(ex: Any, symbol: str, state: dict, reason: str, dry: bool) -> None:
    t = state.get("trend")
    if not t:
        return
    print(f"  TREND EXIT: {reason}")
    if not dry:
        try:
            hx.place_market(ex, symbol, "sell" if t["side"] == "long" else "buy", t["side"], t["qty"], reduce_only=True)
        except Exception as exc:
            gs.log_event("trend_close_gagal", err=f"{type(exc).__name__}: {exc}")
            return  # state trend dipertahankan -> dicoba lagi poll berikutnya
    state.pop("trend", None)


def manage_trend(ex: Any, symbol: str, df: Any, regime: str, price: float, state: dict, cfg: dict, dry: bool) -> None:
    t = state.get("trend")
    if not t:
        return
    row = df.iloc[-1].copy()
    row["low"], row["high"] = min(row["low"], price), max(row["high"], price)  # cek stop juga di antara bar
    out, reason, _ = check_trend_exit(t["side"], t["entry"], t["stop"], row, regime, cfg)
    if out:
        close_trend(ex, symbol, state, reason, dry)
        return
    new = update_trailing_stop(t["side"], t["stop"], row, cfg)
    if new != t["stop"]:
        t["stop"] = new
        print(f"  trailing stop -> {new:.2f}")


# ------------------------------------------------------------------ satu siklus
def shutdown_all(ex: Any, symbol: str, state: dict, reason: str, dry: bool) -> None:
    stop_grid(ex, reason, dry)
    close_trend(ex, symbol, state, reason, dry)


def run_once(ex: Any, pub: Any, symbol: str, state: dict, cfg: dict = HYBRID) -> dict:
    dry = bool(cfg["dry_run"])
    print(f"\n[{datetime.now():%H:%M:%S}] {symbol}")
    c = hx.closed_candles(pub, symbol, cfg["candle_granularity"], cfg["candle_limit"])
    if len(c) < cfg["warmup_bars"]:
        print(f"  data kurang: {len(c)}/{cfg['warmup_bars']} bar")
        return state
    df = classify_regimes(hx.to_df(c), cfg)
    latest = df.iloc[-1]
    regime = str(latest["regime"])
    price = float(c[-1]["c"])
    print(f"  Regime {regime} | close={price:.2f} ADX={latest['adx']:.1f} ATR%={latest['atr_pct']:.2f}")

    # bar baru? transisi HANYA diperbarui per candle tertutup (konfirmasi/cooldown dihitung dalam BAR, bukan poll)
    bar_ts = int(c[-1]["t"])
    new_bar = bar_ts != state.get("last_bar_ts")
    if new_bar:
        state["bar_counter"] = int(state.get("bar_counter", 0)) + 1
        state["last_bar_ts"] = bar_ts

    tm = TransitionManager(cfg)
    if state.get("transition"):
        tm.restore(state["transition"])
    else:  # start dingin: hitung berapa bar terakhir regime-nya sudah sama (konfirmasi tidak mulai dari nol)
        run = 0
        for r in reversed(df["regime"].tolist()):
            if r != regime:
                break
            run += 1
        tm.pending_regime, tm.pending_count = regime, max(0, run - 1)

    equity = hx.equity_usdt(None if dry else ex, cfg.get("initial_capital"))
    ks = KillSwitch(state.get("killswitch", {}).get("peak_equity", equity), cfg)
    ks.restore(state.get("killswitch"))
    ks.update(equity)

    day = state.get("day") or {}
    if day.get("date") != _today():
        day = state["day"] = {"date": _today(), "start_equity": equity, "halted": False}
    dd_day = (equity - day["start_equity"]) / day["start_equity"] if day["start_equity"] > 0 else 0.0
    if dd_day <= -float(cfg["daily_dd_limit"]) and not day["halted"]:
        day["halted"] = True
        gs.log_event("daily_dd_halt", dd=f"{dd_day:.2%}")
        shutdown_all(ex, symbol, state, f"daily drawdown {dd_day:.2%}", dry)

    if ks.is_halted() or day["halted"]:
        why = ks.state.reason or "batas rugi harian"
        print(f"  HALTED ({why}) - tidak ada order baru")
        if ks.is_halted() and not state.get("halt_cleaned"):
            shutdown_all(ex, symbol, state, f"kill switch: {why}", dry)
            state["halt_cleaned"] = True
        state.update(transition=tm.snapshot(), killswitch=ks.snapshot(), equity=equity)
        save_state(state)
        return state

    action, module = tm.update(int(state.get("bar_counter", 0)), regime) if new_bar else ("HOLD", None)
    print(f"  Transisi: {action} {module.value if module else '-'} | aktif={tm.active.value}"
          f" | konfirmasi {tm.pending_count}/{cfg['confirmation_bars']}")

    if action == "DEACTIVATE":
        if module == Module.GRID:
            stop_grid(ex, "hybrid: regime berubah", dry)
        elif module == Module.TREND:
            close_trend(ex, symbol, state, "regime berubah", dry)
    elif action == "ACTIVATE":
        if module == Module.GRID:
            open_grid(ex, symbol, c, cfg, dry)
        elif module == Module.TREND:
            open_trend(ex, symbol, df, regime, equity, state, cfg, dry)

    if tm.active == Module.GRID and action != "ACTIVATE":
        run_grid(ex, symbol, c, cfg, int(time.time()) // max(1, cfg["poll_interval_sec"]), dry)
    elif tm.active == Module.TREND:
        manage_trend(ex, symbol, df, regime, price, state, cfg, dry)

    state.update(transition=tm.snapshot(), killswitch=ks.snapshot(), equity=equity,
                 last_run=datetime.now().isoformat(), regime=regime)
    save_state(state)
    return state


# ------------------------------------------------------------------ CLI
def main() -> None:
    p = argparse.ArgumentParser(description="Hybrid grid + trend runner")
    p.add_argument("--symbol", default="BTC")
    p.add_argument("--once", action="store_true")
    p.add_argument("--loop", action="store_true")
    p.add_argument("--demo", action="store_true", help="kirim order ke Demo Bitget (butuh konfigurasi Demo lengkap)")
    p.add_argument("--dry-run", action="store_true", help="hitung & log saja (default tanpa --demo)")
    p.add_argument("--interval", type=int, default=None)
    a = p.parse_args()
    if not (a.once or a.loop):
        p.error("pilih --once atau --loop")
    if a.demo and a.dry_run:
        p.error("--demo dan --dry-run tidak bisa bersamaan")
    if a.demo:
        HYBRID["dry_run"], HYBRID["demo"] = False, True
    if a.dry_run:
        HYBRID["dry_run"] = True
    if a.interval:
        HYBRID["poll_interval_sec"] = max(10, a.interval)

    if not validate_all():
        sys.exit("Validasi gagal - perbaiki konfigurasi dulu")

    symbol = hx.norm_symbol(a.symbol)
    pub = hx.public_exchange()
    ex = None if HYBRID["dry_run"] else hx.trade_exchange()
    if ex is not None:
        symbol = hx.check_symbol(ex, symbol)
    print(f"Hybrid {symbol} | dry_run={HYBRID['dry_run']} | tf={HYBRID['candle_granularity']} | poll={HYBRID['poll_interval_sec']}s")

    state = load_state()
    if a.once:
        run_once(ex, pub, symbol, state)
        return
    try:
        while True:
            try:
                state = run_once(ex, pub, symbol, state)
            except Exception as exc:  # satu siklus gagal tidak boleh mematikan bot
                gs.log_event("hybrid_error", err=f"{type(exc).__name__}: {exc}")
            time.sleep(HYBRID["poll_interval_sec"])
    except KeyboardInterrupt:
        print("\nDihentikan. State di hybrid_state.json. Order grid MASIH ada di exchange bila sesi aktif.")


if __name__ == "__main__":
    main()
