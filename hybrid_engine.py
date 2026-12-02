"""
hybrid_engine.py — State machine 4-regime + transition manager.
ATURAN INTI:
  - EXIT instan saat regime berubah (safety, anti-crash)
  - ENTER butuh N bar konfirmasi + cooldown (anti-whipsaw)
"""
from enum import Enum
from dataclasses import dataclass, field
from typing import Optional, Tuple
import pandas as pd
import numpy as np


class Regime(Enum):
    TREND_UP = 'TREND_UP'
    TREND_DOWN = 'TREND_DOWN'
    RANGE = 'RANGE'
    HIGH_VOL = 'HIGH_VOL'


class Module(Enum):
    TREND = 'TREND'
    GRID = 'GRID'
    FLAT = 'FLAT'


# ═══════════════════════════════════════════════════════════
# INDICATORS (jika indikator.py sudah punya, tinggal pakai)
# ═══════════════════════════════════════════════════════════
def _compute_indicators_if_missing(df, cfg):
    """
    Hitung ADX, ATR, EMA, ATR percentile jika belum ada.
    Jika indikator.py sudah menyediakannya, fungsi ini tidak akan
    menimpa kolom yang sudah ada.
    """
    df = df.copy()

    if 'atr' not in df.columns:
        tr = np.maximum(
            df['high'] - df['low'],
            np.maximum((df['high'] - df['close'].shift()).abs(),
                       (df['low'] - df['close'].shift()).abs())
        )
        df['atr'] = tr.rolling(14).mean()

    if 'atr_pct' not in df.columns:
        df['atr_pct'] = df['atr'].rolling(100).rank(pct=True)

    if 'adx' not in df.columns:
        up = df['high'].diff()
        down = -df['low'].diff()
        plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0), index=df.index)
        minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0), index=df.index)
        atr14 = df['atr'].replace(0, np.nan)
        plus_di = 100 * plus_dm.ewm(alpha=1/14).mean() / atr14
        minus_di = 100 * minus_dm.ewm(alpha=1/14).mean() / atr14
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
        df['adx'] = dx.ewm(alpha=1/14).mean()

    if 'ema_fast' not in df.columns:
        df['ema_fast'] = df['close'].ewm(span=cfg['ema_fast']).mean()
    if 'ema_slow' not in df.columns:
        df['ema_slow'] = df['close'].ewm(span=cfg['ema_slow']).mean()

    return df


# ═══════════════════════════════════════════════════════════
# REGIME CLASSIFIER (hysteresis — tidak flip-flop)
# ═══════════════════════════════════════════════════════════
def classify_regimes(df, cfg):
    """
    Hysteresis:
      - RANGE→TREND butuh ADX > adx_trend
      - TREND→RANGE butuh ADX < adx_range
      - HIGH_VOL override semua, restore saat atr_pct < restore threshold
    """
    df = _compute_indicators_if_missing(df, cfg)
    reg = ['RANGE'] * len(df)
    cur = 'RANGE'

    for i in range(1, len(df)):
        adx = df['adx'].iloc[i]
        atrp = df['atr_pct'].iloc[i]
        ef = df['ema_fast'].iloc[i]
        es = df['ema_slow'].iloc[i]

        if pd.isna(adx) or pd.isna(atrp):
            reg[i] = cur
            continue

        if cur != 'HIGH_VOL' and atrp > cfg['atr_pctile_high']:
            cur = 'HIGH_VOL'
        elif cur == 'HIGH_VOL':
            if atrp < cfg['atr_pctile_restore']:
                cur = 'RANGE'
        elif cur == 'RANGE':
            if adx > cfg['adx_trend']:
                cur = 'TREND_UP' if ef > es else 'TREND_DOWN'
        elif cur in ('TREND_UP', 'TREND_DOWN'):
            if adx < cfg['adx_range']:
                cur = 'RANGE'
            elif cur == 'TREND_UP' and ef < es:
                cur = 'TREND_DOWN'
            elif cur == 'TREND_DOWN' and ef > es:
                cur = 'TREND_UP'
        reg[i] = cur

    df['regime'] = reg
    return df


# ═══════════════════════════════════════════════════════════
# TRANSITION MANAGER — inti "otomatis berhenti saat trend berubah"
# ═══════════════════════════════════════════════════════════
class TransitionManager:
    """
    Aturan asimetris:
      - DEACTIVATE: instan (no confirmation) — safety
      - ACTIVATE: butuh confirmation_bars + cooldown_bars — anti-whipsaw
    """

    def __init__(self, cfg):
        self.cfg = cfg
        self.active = Module.FLAT
        self.pending_regime = None
        self.pending_count = 0
        self.last_switch_bar = -999
        self.transition_log = []

    def _required_module(self, regime):
        if regime in ('TREND_UP', 'TREND_DOWN'):
            return Module.TREND
        if regime == 'RANGE':
            return Module.GRID
        return Module.FLAT  # HIGH_VOL

    def update(self, bar_idx: int, regime: str) -> Tuple[str, Optional[Module]]:
        """
        Return: (action, module)
          action = 'DEACTIVATE' | 'ACTIVATE' | 'HOLD'
          module = module yang aktif/sebelumnya (untuk DEACTIVATE) atau
                   module baru (untuk ACTIVATE), None untuk HOLD
        """
        required = self._required_module(regime)

        # Track pending
        if regime != self.pending_regime:
            self.pending_regime = regime
            self.pending_count = 1
        else:
            self.pending_count += 1

        # ── EXIT INSTAN ──
        if self.active != Module.FLAT and self.active != required:
            prev = self.active
            self.active = Module.FLAT
            self.last_switch_bar = bar_idx
            self.transition_log.append({
                'bar': bar_idx, 'from': prev.value,
                'to': 'FLAT', 'regime': regime, 'reason': 'regime_change'
            })
            return 'DEACTIVATE', prev

        # ── ACTIVATE dengan konfirmasi ──
        if self.active == Module.FLAT and required != Module.FLAT:
            if self.pending_count < self.cfg['confirmation_bars']:
                return 'HOLD', None
            if bar_idx - self.last_switch_bar < self.cfg['cooldown_bars']:
                return 'HOLD', None
            self.active = required
            self.last_switch_bar = bar_idx
            self.transition_log.append({
                'bar': bar_idx, 'from': 'FLAT',
                'to': required.value, 'regime': regime, 'reason': 'confirmed'
            })
            return 'ACTIVATE', required

        return 'HOLD', None

    def snapshot(self):
        """Untuk persist ke JSON."""
        return {
            'active': self.active.value,
            'pending_regime': self.pending_regime,
            'pending_count': self.pending_count,
            'last_switch_bar': self.last_switch_bar,
            'transition_log': self.transition_log[-50:],  # keep last 50
        }

    def restore(self, snap):
        """Restore dari JSON."""
        if not snap:
            return
        try:
            self.active = Module(snap.get('active', 'FLAT'))
            self.pending_regime = snap.get('pending_regime')
            self.pending_count = snap.get('pending_count', 0)
            self.last_switch_bar = snap.get('last_switch_bar', -999)
            self.transition_log = snap.get('transition_log', [])
        except (ValueError, KeyError) as e:
            print(f"[transition] WARN: restore gagal ({e}), start fresh")


# ═══════════════════════════════════════════════════════════
# KILL SWITCH
# ═══════════════════════════════════════════════════════════
@dataclass
class KillSwitchState:
    halted: bool = False
    reason: str = ''
    halted_at: float = 0.0
    peak_equity: float = 0.0


class KillSwitch:
    def __init__(self, initial_equity, cfg):
        self.cfg = cfg
        self.state = KillSwitchState(peak_equity=initial_equity)

    def update(self, equity):
        if equity > self.state.peak_equity:
            self.state.peak_equity = equity

        if self.state.peak_equity <= 0:
            return

        dd = (equity - self.state.peak_equity) / self.state.peak_equity

        if not self.state.halted and dd < -self.cfg['max_total_dd']:
            import time
            self.state.halted = True
            self.state.reason = f'max_dd_breach ({dd:.2%})'
            self.state.halted_at = time.time()
            print(f"🚨 KILL SWITCH: {self.state.reason}")
            return True

        return False

    def is_halted(self):
        return self.state.halted

    def snapshot(self):
        return {
            'halted': self.state.halted,
            'reason': self.state.reason,
            'halted_at': self.state.halted_at,
            'peak_equity': self.state.peak_equity,
        }

    def restore(self, snap):
        if not snap:
            return
        self.state.halted = snap.get('halted', False)
        self.state.reason = snap.get('reason', '')
        self.state.halted_at = snap.get('halted_at', 0.0)
        self.state.peak_equity = snap.get('peak_equity', self.state.peak_equity)
