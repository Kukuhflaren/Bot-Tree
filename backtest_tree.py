"""
============================================================
BACKTEST JUJUR — Validasi Sebelum Live untuk Bot-Tree_v1.py
============================================================
Menerapkan:
  1. Tanpa look-ahead bias (keputusan bar t-1 dieksekusi di bar t)
  2. Fee maker/taker + slippage dinamis saat volatilitas tinggi + funding rate
  3. Out-of-Sample (OOS) minimum 30% data terakhir
  4. Walk-Forward Validation (rolling train/test windows)
  5. Monte Carlo Trade Shuffle (distribusi drawdown & return)
  6. Parameter Robustness (±20% variasi grid_spacing, adx_trend, atr_stop_mult)

Usage:
  python backtest_tree.py --symbol BTCUSDT --csv data_btc_15m.csv
  python backtest_tree.py --symbol BTCUSDT --bars 1500
"""
import argparse
import importlib.util
import math
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
import pandas as pd

# Load Bot-Tree_v1.py secara dinamis meskipun nama file mengandung tanda hubung
_BOT_PATH = Path(__file__).with_name("Bot-Tree_v2.py")
_SPEC = importlib.util.spec_from_file_location("bot_tree_v2", _BOT_PATH)
bot = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(bot)


def fetch_or_load_ohlcv(symbol: str, csv_path: str | None = None, bars: int = 1200) -> pd.DataFrame:
    if csv_path:
        df = pd.read_csv(csv_path)
        df.columns = [c.strip().lower() for c in df.columns]
        if "ts" in df.columns:
            df["ts"] = pd.to_datetime(df["ts"])
        else:
            df["ts"] = pd.date_range("2025-01-01", periods=len(df), freq="15min")
        for col in ("open", "high", "low", "close"):
            df[col] = df[col].astype(float)
        return df.reset_index(drop=True)

    # Coba ambil dari Bitget publik; fallback sintetis jika offline
    try:
        client = bot.BitgetClient(bot.CFG)
        raw = client.get_candles(symbol, granularity=bot.CFG["granularity"], limit=min(bars, 1000))
        if raw and len(raw) >= 300:
            df = pd.DataFrame(raw, columns=["ts", "open", "high", "low", "close", "bv", "qv"])
            df["ts"] = pd.to_datetime(df["ts"].astype("int64"), unit="ms")
            for col in ("open", "high", "low", "close"):
                df[col] = df[col].astype(float)
            return df.reset_index(drop=True)
    except Exception as e:
        print(f"[DATA] Fetch API gagal ({e}), menggunakan data sintetis multi-regime.")

    rng = np.random.default_rng(2026)
    n = max(bars, 900)
    ts = pd.date_range("2025-06-01", periods=n, freq="15min")
    prices = [65000.0]
    for i in range(1, n):
        phase = (i // 180) % 3
        if phase == 0:      # Ranging
            drift, vol = 0.0, 0.0022
        elif phase == 1:    # Uptrend
            drift, vol = 0.00045, 0.0028
        else:               # Downtrend / volatile
            drift, vol = -0.00040, 0.0035
        ret = drift + rng.normal(0.0, vol)
        prices.append(max(100.0, prices[-1] * (1.0 + ret)))

    close = np.array(prices)
    spread_w = np.abs(rng.normal(0.0015, 0.0008, size=n)) * close
    high = close + spread_w
    low = np.maximum(1.0, close - spread_w)
    open_px = np.roll(close, 1)
    open_px[0] = close[0]
    return pd.DataFrame({"ts": ts, "open": open_px, "high": high, "low": low, "close": close})


def run_backtest_honest(
    df_raw: pd.DataFrame,
    cfg: Dict[str, Any],
    funding_rate_8h: float = 0.0001,
) -> Tuple[pd.DataFrame, List[Dict[str, Any]]]:
    """
    Backtest tanpa look-ahead bias:
    - Sinyal, regime, dan range_bounds dibaca dari bar t-1 (shifted), dieksekusi di bar t.
    - Slippage naik otomatis saat atr_pct > 0.80.
    - Funding rate dipotong setiap 32 bar (8 jam pada timeframe 15m) untuk posisi terbuka.
    """
    df = bot.enrich_indicators(df_raw, cfg)
    df = bot.classify_regimes(df, cfg)

    # Geser sinyal 1 bar agar tidak ada look-ahead bias
    df["sig_regime"] = df["regime"].shift(1)
    df["sig_atr"] = df["atr"].shift(1)
    df["sig_atr_pct"] = df["atr_pct"].shift(1)
    df["sig_ema_fast"] = df["ema_fast"].shift(1)
    df["sig_ema_slow"] = df["ema_slow"].shift(1)
    df["prev_ema_fast"] = df["ema_fast"].shift(2)
    df["prev_ema_slow"] = df["ema_slow"].shift(2)
    df["sig_rlo"] = df["range_low"].shift(1)
    df["sig_rhi"] = df["range_high"].shift(1)

    cash = float(cfg["capital_usdt"])
    lev = float(cfg["leverage"])
    peak = cash
    halted = False

    maker_fee = float(cfg["maker_bps"]) / 10_000.0
    taker_fee = float(cfg["taker_bps"]) / 10_000.0
    base_slip = float(cfg["slippage_bps"]) / 10_000.0

    tm = {"active": "FLAT", "pending_regime": None, "pending_count": 0, "last_switch_bar": -999}
    trend_pos: Dict[str, Any] | None = None
    grid_state: Dict[str, Any] | None = None

    trades: List[Dict[str, Any]] = []
    curve: List[Dict[str, Any]] = []

    def slip_rate(atrp: float) -> float:
        if pd.notna(atrp) and atrp > 0.80:
            return base_slip * 3.0  # pelebaran spread saat volatilitas tinggi
        return base_slip

    def unrealized(px: float) -> float:
        u = 0.0
        if trend_pos:
            if trend_pos["side"] == "long":
                u += (px - trend_pos["entry"]) * trend_pos["qty"]
            else:
                u += (trend_pos["entry"] - px) * trend_pos["qty"]
        if grid_state:
            for tp in grid_state["tp_levels"]:
                u += (px - tp["entry"]) * tp["qty"]
        return u

    def flatten_all(exec_px: float, reason: str, atrp: float):
        nonlocal cash, trend_pos, grid_state
        slp = slip_rate(atrp)
        if trend_pos:
            if trend_pos["side"] == "long":
                fill_px = exec_px * (1.0 - slp)
                gross = (fill_px - trend_pos["entry"]) * trend_pos["qty"]
            else:
                fill_px = exec_px * (1.0 + slp)
                gross = (trend_pos["entry"] - fill_px) * trend_pos["qty"]
            fee = abs(trend_pos["qty"]) * fill_px * taker_fee
            net = gross - fee
            cash += net
            trades.append({"module": "TREND", "pnl": net, "reason": reason})
            trend_pos = None

        if grid_state:
            fill_px = exec_px * (1.0 - slp)
            for tp in grid_state["tp_levels"]:
                gross = (fill_px - tp["entry"]) * tp["qty"]
                fee = tp["qty"] * fill_px * taker_fee
                net = gross - fee
                cash += net
                trades.append({"module": "GRID", "pnl": net, "reason": reason})
            grid_state = None

    start_bar = min(int(cfg["warmup_bars"]), max(2, len(df) - 1))
    for i in range(start_bar, len(df)):
        row = df.iloc[i]
        open_px = float(row["open"])
        high_px = float(row["high"])
        low_px = float(row["low"])
        close_px = float(row["close"])
        regime = str(row["sig_regime"]) if pd.notna(row["sig_regime"]) else "RANGE"
        atr_val = float(row["sig_atr"]) if pd.notna(row["sig_atr"]) else 0.0
        atrp = float(row["sig_atr_pct"]) if pd.notna(row["sig_atr_pct"]) else 0.5

        if atr_val <= 0:
            curve.append({"ts": row["ts"], "equity": cash})
            continue

        # Funding rate setiap 8 jam (32 bar pada 15m)
        if i % 32 == 0:
            notional_open = 0.0
            if trend_pos:
                notional_open += trend_pos["qty"] * close_px
            if grid_state:
                notional_open += sum(tp["qty"] * close_px for tp in grid_state["tp_levels"])
            cash -= notional_open * funding_rate_8h

        eq_before = cash + unrealized(open_px)
        peak = max(peak, eq_before)
        dd = (eq_before - peak) / peak if peak > 0 else 0.0
        if not halted and dd < -float(cfg["max_total_dd"]):
            halted = True
            flatten_all(open_px, "kill_switch", atrp)

        if halted:
            curve.append({"ts": row["ts"], "equity": cash})
            continue

        # Cek proteksi range-break pada grid aktif
        if tm["active"] == "GRID" and grid_state:
            rlo = grid_state["range_low"]
            rhi = grid_state["range_high"]
            buf = float(cfg["range_buffer_pct"]) + float(cfg.get("grid_break_buffer_pct", 0.005))
            if low_px < rlo * (1.0 - buf) or high_px > rhi * (1.0 + buf):
                flatten_all(close_px, "grid_range_break", atrp)
                tm["active"] = "FLAT"
                tm["last_switch_bar"] = i
                curve.append({"ts": row["ts"], "equity": cash})
                continue

        tm, action, module = bot.update_transition(tm, i, regime, cfg)

        if action == "DEACTIVATE":
            flatten_all(open_px, "regime_change", atrp)

        elif action == "ACTIVATE":
            eq_now = cash + unrealized(open_px)
            if module == "TREND":
                ef, es = float(row["sig_ema_fast"]), float(row["sig_ema_slow"])
                pef, pes = float(row["prev_ema_fast"]), float(row["prev_ema_slow"])
                stop_dist = float(cfg["atr_stop_mult"]) * atr_val
                side = None
                if regime == "TREND_UP" and ef > es and pef <= pes:
                    side = "long"
                elif regime == "TREND_DOWN" and ef < es and pef >= pes:
                    side = "short"

                if side and stop_dist > 0:
                    qty = min((eq_now * float(cfg["risk_per_trade"])) / stop_dist, (eq_now * lev) / open_px)
                    if qty > 0:
                        slp = slip_rate(atrp)
                        entry_px = open_px * (1.0 + slp if side == "long" else 1.0 - slp)
                        stop_px = entry_px - stop_dist if side == "long" else entry_px + stop_dist
                        cash -= qty * entry_px * taker_fee
                        trend_pos = {"side": side, "entry": entry_px, "qty": qty, "stop": stop_px}

            elif module == "GRID" and pd.notna(row["sig_rlo"]) and pd.notna(row["sig_rhi"]):
                rlo, rhi = float(row["sig_rlo"]), float(row["sig_rhi"])
                buys, _ = bot.build_grid_levels(open_px, rlo, rhi, cfg)
                max_inv = eq_now * lev * float(cfg["max_inventory_pct"])
                slot = eq_now * float(cfg["qty_per_grid_pct"])
                buy_levels = []
                committed = 0.0
                for bp in buys:
                    if committed + slot > max_inv + 1e-9:
                        break
                    buy_levels.append({"price": bp, "qty": slot / bp, "filled": False})
                    committed += slot
                grid_state = {
                    "range_low": rlo,
                    "range_high": rhi,
                    "buy_levels": buy_levels,
                    "tp_levels": [],
                }

        # Manajemen posisi TREND
        if trend_pos and tm["active"] == "TREND":
            side = trend_pos["side"]
            if side == "long":
                if low_px <= trend_pos["stop"]:
                    flatten_all(trend_pos["stop"], "trail_stop", atrp)
                elif regime == "TREND_DOWN":
                    flatten_all(close_px, "regime_flip", atrp)
                else:
                    trend_pos["stop"] = max(trend_pos["stop"], close_px - float(cfg["trail_atr_mult"]) * atr_val)
            else:
                if high_px >= trend_pos["stop"]:
                    flatten_all(trend_pos["stop"], "trail_stop", atrp)
                elif regime == "TREND_UP":
                    flatten_all(close_px, "regime_flip", atrp)
                else:
                    trend_pos["stop"] = min(trend_pos["stop"], close_px + float(cfg["trail_atr_mult"]) * atr_val)

        # Simulasi fill GRID (maker fee + batas max_inventory_pct)
        if grid_state and tm["active"] == "GRID":
            eq_now = cash + unrealized(close_px)
            max_inv = eq_now * lev * float(cfg["max_inventory_pct"])
            sp = float(cfg["grid_spacing"])

            for lvl in grid_state["buy_levels"]:
                if lvl["filled"]:
                    continue
                if low_px <= lvl["price"]:
                    filled_val = sum(tp["entry"] * tp["qty"] for tp in grid_state["tp_levels"])
                    add_val = lvl["price"] * lvl["qty"]
                    if filled_val + add_val > max_inv + 1e-9:
                        continue
                    lvl["filled"] = True
                    cash -= add_val * maker_fee
                    grid_state["tp_levels"].append({
                        "entry": lvl["price"],
                        "price": lvl["price"] * (1.0 + sp),
                        "qty": lvl["qty"],
                    })

            rem_tp = []
            for tp in grid_state["tp_levels"]:
                if high_px >= tp["price"]:
                    gross = (tp["price"] - tp["entry"]) * tp["qty"]
                    fee = tp["qty"] * tp["price"] * maker_fee
                    net = gross - fee
                    cash += net
                    trades.append({"module": "GRID", "pnl": net, "reason": "grid_cycle"})
                    for lvl in grid_state["buy_levels"]:
                        if abs(lvl["price"] - tp["entry"]) < 1e-6:
                            lvl["filled"] = False
                            break
                else:
                    rem_tp.append(tp)
            grid_state["tp_levels"] = rem_tp

        curve.append({"ts": row["ts"], "equity": cash + unrealized(close_px)})

    return pd.DataFrame(curve), trades


def summarize_metrics(curve: pd.DataFrame, trades: List[Dict[str, Any]], init_cap: float) -> Dict[str, float]:
    if curve.empty or len(curve) < 2:
        return {"return_pct": 0.0, "max_dd_pct": 0.0, "sharpe": 0.0, "trades": 0, "win_rate_pct": 0.0}
    eq = curve["equity"].values.astype(float)
    ret = np.diff(eq) / np.where(eq[:-1] == 0, 1.0, eq[:-1])
    peak = np.maximum.accumulate(eq)
    max_dd = float(((eq - peak) / np.where(peak == 0, 1.0, peak)).min()) * 100.0
    std = float(np.std(ret))
    sharpe = (float(np.mean(ret)) / std * math.sqrt(365 * 96)) if std > 1e-12 else 0.0
    wins = sum(1 for t in trades if t["pnl"] > 0)
    return {
        "return_pct": (eq[-1] / init_cap - 1.0) * 100.0,
        "max_dd_pct": max_dd,
        "sharpe": sharpe,
        "trades": len(trades),
        "win_rate_pct": (wins / len(trades) * 100.0) if trades else 0.0,
    }


def walk_forward_validation(df: pd.DataFrame, cfg: Dict[str, Any], splits: int = 4) -> List[Dict[str, Any]]:
    step = len(df) // (splits + 1)
    results = []
    for k in range(splits):
        start = k * step
        end = min(len(df), start + step * 2)
        chunk = df.iloc[start:end].reset_index(drop=True)
        if len(chunk) < cfg["warmup_bars"] + 30:
            continue
        curve, trades = run_backtest_honest(chunk, cfg)
        m = summarize_metrics(curve, trades, cfg["capital_usdt"])
        results.append({"window": k + 1, "bars": len(chunk), **m})
    return results


def monte_carlo_shuffle(trades: List[Dict[str, Any]], init_cap: float, sims: int = 500) -> Dict[str, float]:
    if not trades:
        return {"p5_return_pct": 0.0, "median_return_pct": 0.0, "p95_worst_dd_pct": 0.0}
    rng = np.random.default_rng(42)
    pnls = np.array([t["pnl"] for t in trades], dtype=float)
    final_rets = []
    worst_dds = []
    for _ in range(sims):
        shuffled = rng.permutation(pnls)
        eq = init_cap + np.cumsum(shuffled)
        eq = np.insert(eq, 0, init_cap)
        peak = np.maximum.accumulate(eq)
        dd = float(((eq - peak) / np.where(peak == 0, 1.0, peak)).min()) * 100.0
        final_rets.append((eq[-1] / init_cap - 1.0) * 100.0)
        worst_dds.append(dd)
    return {
        "p5_return_pct": float(np.percentile(final_rets, 5)),
        "median_return_pct": float(np.percentile(final_rets, 50)),
        "p95_worst_dd_pct": float(np.percentile(worst_dds, 5)),  # persentil 5 karena DD bernilai negatif
    }


def parameter_robustness(df: pd.DataFrame, base_cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    checks = []
    for param in ("grid_spacing", "adx_trend", "atr_stop_mult"):
        for mult in (0.8, 1.0, 1.2):
            c = dict(base_cfg)
            c[param] = base_cfg[param] * mult
            curve, trades = run_backtest_honest(df, c)
            m = summarize_metrics(curve, trades, c["capital_usdt"])
            checks.append({"param": param, "mult": f"{mult:.1f}x", "val": round(c[param], 4), **m})
    return checks


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--symbol", default="BTCUSDT")
    p.add_argument("--csv", default=None, help="Path file CSV OHLCV opsional")
    p.add_argument("--bars", type=int, default=1500)
    args = p.parse_args()

    if not bot.validate_fee(bot.CFG):
        raise SystemExit("Config gagal validasi fee-aware.")

    df = fetch_or_load_ohlcv(args.symbol, args.csv, args.bars)
    split_idx = int(len(df) * 0.70)  # 70% In-Sample, 30% Out-of-Sample
    df_is = df.iloc[:split_idx].reset_index(drop=True)
    df_oos = df.iloc[split_idx - bot.CFG["warmup_bars"]:].reset_index(drop=True)

    print(f"\n[1/4] IN-SAMPLE (70% = {len(df_is)} bars) & OUT-OF-SAMPLE (30% = {len(df) - split_idx} bars)")
    c_is, t_is = run_backtest_honest(df_is, bot.CFG)
    c_oos, t_oos = run_backtest_honest(df_oos, bot.CFG)
    print("  IS :", summarize_metrics(c_is, t_is, bot.CFG["capital_usdt"]))
    print("  OOS:", summarize_metrics(c_oos, t_oos, bot.CFG["capital_usdt"]))

    print("\n[2/4] WALK-FORWARD VALIDATION")
    for w in walk_forward_validation(df, bot.CFG, splits=4):
        print(" ", w)

    print("\n[3/4] MONTE CARLO TRADE SHUFFLE (500x pada OOS)")
    print(" ", monte_carlo_shuffle(t_oos, bot.CFG["capital_usdt"], sims=500))

    print("\n[4/4] PARAMETER ROBUSTNESS (±20% pada OOS)")
    for row in parameter_robustness(df_oos, bot.CFG):
        print(" ", row)


if __name__ == "__main__":
    main()
