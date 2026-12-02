"""
trend_module.py — Trend logic terpisah dari grid.
Single responsibility: deteksi entry/exit trend, trailing stop.
TIDAK menangani order — order tetap via bitget_orders.py.
"""
from dataclasses import dataclass
from typing import Optional
import pandas as pd


@dataclass
class TrendSignal:
    action: str          # 'long' | 'short' | 'exit' | 'hold'
    qty: float
    stop: float
    reason: str


def _sizing(equity, price, stop_distance, risk_pct, max_leverage=5):
    """
    Fee-aware sizing. stop_distance = jarak ke stop (dalam harga, bukan %).
    Return qty (dalam unit aset).
    """
    if stop_distance <= 0 or price <= 0 or equity <= 0:
        return 0.0
    risk_dollars = equity * risk_pct
    qty = risk_dollars / stop_distance
    # Cap leverage
    max_qty = equity * max_leverage / price
    return min(qty, max_qty)


def detect_trend_entry(df, regime, equity, cfg, max_leverage=5, require_cross=True) -> TrendSignal:
    """
    Deteksi entry trend pada bar terakhir.
    Asumsi df punya kolom: ema_fast, ema_slow, atr, close.
    """
    if len(df) < 3:
        return TrendSignal('hold', 0, 0, 'insufficient_bars')

    row = df.iloc[-1]
    prev = df.iloc[-2]

    if pd.isna(row.get('atr')) or row['atr'] <= 0:
        return TrendSignal('hold', 0, 0, 'atr_invalid')

    stop_distance = cfg['atr_stop_mult'] * row['atr']

    if regime == 'TREND_UP':
        cross_up = (row['ema_fast'] > row['ema_slow']
                    and (not require_cross or prev['ema_fast'] <= prev['ema_slow']))
        if cross_up:
            qty = _sizing(equity, row['close'], stop_distance,
                          cfg['risk_per_trade_trend'], max_leverage)
            stop = row['close'] - stop_distance
            return TrendSignal('long', qty, stop, 'ema_cross_up' if require_cross else 'regime_aligned_up')

    elif regime == 'TREND_DOWN':
        cross_dn = (row['ema_fast'] < row['ema_slow']
                    and (not require_cross or prev['ema_fast'] >= prev['ema_slow']))
        if cross_dn:
            qty = _sizing(equity, row['close'], stop_distance,
                          cfg['risk_per_trade_trend'], max_leverage)
            stop = row['close'] + stop_distance
            return TrendSignal('short', qty, stop, 'ema_cross_down' if require_cross else 'regime_aligned_down')

    return TrendSignal('hold', 0, 0, '')


def check_trend_exit(position_side, entry_price, current_stop, row, regime, cfg):
    """
    Cek apakah posisi trend harus exit.
    position_side: 'long' | 'short'
    Return: (should_exit, reason, exit_price_if_stop)
    """
    if position_side == 'long':
        if row['low'] <= current_stop:
            return True, 'trailing_stop', current_stop
        if regime == 'TREND_DOWN':
            return True, 'regime_flip', None
    elif position_side == 'short':
        if row['high'] >= current_stop:
            return True, 'trailing_stop', current_stop
        if regime == 'TREND_UP':
            return True, 'regime_flip', None
    return False, '', None


def update_trailing_stop(position_side, current_stop, row, cfg):
    """Update stop ATR-trailing setiap bar."""
    if row.get('atr') is None or pd.isna(row['atr']):
        return current_stop

    if position_side == 'long':
        new_stop = row['close'] - cfg['trail_atr_mult'] * row['atr']
        return max(current_stop, new_stop)
    if position_side == 'short':
        new_stop = row['close'] + cfg['trail_atr_mult'] * row['atr']
        return min(current_stop, new_stop)
    return current_stop

