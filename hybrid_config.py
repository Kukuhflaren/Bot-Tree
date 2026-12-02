"""
hybrid_config.py — Konfigurasi hybrid, override config.py tanpa mengubahnya.
Semua parameter hybrid ada di sini. Ubah via env jika perlu.
"""
import os

# Import config.py yang sudah ada — kita TIDAK mengubahnya
try:
    from config import *  # noqa: F401,F403
except ImportError:
    print("[hybrid_config] WARN: config.py tidak ditemukan, pakai default internal")


HYBRID = {
    # ═══ Regime thresholds (hysteresis) ═══
    'adx_trend': float(os.getenv('HY_ADX_TREND', '25')),
    'adx_range': float(os.getenv('HY_ADX_RANGE', '20')),
    'atr_pctile_high': float(os.getenv('HY_ATR_HIGH', '0.85')),
    'atr_pctile_restore': float(os.getenv('HY_ATR_RESTORE', '0.70')),
    'warmup_bars': int(os.getenv('HY_WARMUP', '250')),

    # ═══ Transition — EXIT instan, ENTER konfirmasi ═══
    'confirmation_bars': int(os.getenv('HY_CONFIRM', '3')),
    'cooldown_bars': int(os.getenv('HY_COOLDOWN', '6')),

    # ═══ Trend module ═══
    'ema_fast': int(os.getenv('HY_EMA_FAST', '20')),
    'ema_slow': int(os.getenv('HY_EMA_SLOW', '50')),
    'atr_stop_mult': float(os.getenv('HY_ATR_STOP', '2.5')),
    'trail_atr_mult': float(os.getenv('HY_TRAIL_ATR', '3.0')),
    'risk_per_trade_trend': float(os.getenv('HY_RISK_TREND', '0.008')),

    # ═══ Grid module — WAJIB fee-aware ═══
    'grid_levels': int(os.getenv('HY_GRID_LEVELS', '5')),
    'grid_spacing': float(os.getenv('HY_GRID_SPACING', '0.012')),  # 1.2%
    'qty_per_grid_pct': float(os.getenv('HY_GRID_QTY_PCT', '0.04')),
    'max_inventory_pct': float(os.getenv('HY_GRID_MAX_INV', '0.40')),
    'range_lookback': int(os.getenv('HY_GRID_LOOKBACK', '200')),
    'range_buffer_pct': float(os.getenv('HY_GRID_BUFFER', '0.03')),

    # ═══ Kill switch ═══
    'max_total_dd': float(os.getenv('HY_MAX_DD', '0.20')),
    'daily_dd_limit': float(os.getenv('HY_DAILY_DD', '0.05')),

    # ═══ Loop ═══
    'poll_interval_sec': int(os.getenv('HY_POLL', '60')),
    'candle_granularity': os.getenv('HY_GRANULARITY', '15m'),
    'candle_limit': int(os.getenv('HY_CANDLE_LIMIT', '300')),

    # ═══ Mode ═══
    'leverage': int(os.getenv('HY_LEVERAGE', '5')),
    'initial_capital': float(os.getenv('MODAL_DEMO_USDT', '40') or 40),
    'dry_run': os.getenv('HY_DRY_RUN', '1') == '1',       # 1 = tidak kirim order
    'demo': os.getenv('HY_DEMO', '1') == '1',             # 1 = paptrading:1
}


def validate_fee_awareness():
    """
    Pastikan grid_spacing > 2× roundtrip fee.
    Jika tidak, setiap cycle pasti rugi fee.
    """
    try:
        from trade_costs import fee_roundtrip_pct
    except ImportError:
        # Fallback manual jika fungsi beda nama
        try:
            from trade_costs import hitung_fee_roundtrip as fee_roundtrip_pct
        except ImportError:
            print("[fee-check] WARN: trade_costs.py tidak ditemukan, "
                  "pakai asumsi maker 2bps + taker 6bps + slip 3bps")
            def fee_roundtrip_pct():
                return (2 + 6 + 3 * 2) / 10_000

    base = fee_roundtrip_pct()
    min_spacing = base * 2.0
    actual = HYBRID['grid_spacing']

    print(f"[fee-check] roundtrip cost = {base:.4%}")
    print(f"[fee-check] min spacing    = {min_spacing:.4%} (2×)")
    print(f"[fee-check] actual spacing = {actual:.4%}")

    ok = actual >= min_spacing
    print(f"[fee-check] status = {'✅ OK' if ok else '❌ TERLALU RAPAT — cycle pasti rugi fee'}")
    return ok


def validate_all():
    """Panggil semua validasi sebelum runner start."""
    ok_fee = validate_fee_awareness()
    ok_dd = 0 < HYBRID['max_total_dd'] <= 0.5
    ok_conf = 1 <= HYBRID['confirmation_bars'] <= 20
    ok_spacing = 0.001 <= HYBRID['grid_spacing'] <= 0.10

    print(f"[validate] max_total_dd={HYBRID['max_total_dd']:.1%} → {'OK' if ok_dd else 'FAIL'}")
    print(f"[validate] confirmation_bars={HYBRID['confirmation_bars']} → {'OK' if ok_conf else 'FAIL'}")
    print(f"[validate] grid_spacing={HYBRID['grid_spacing']:.2%} → {'OK' if ok_spacing else 'FAIL'}")

    return ok_fee and ok_dd and ok_conf and ok_spacing


if __name__ == '__main__':
    print("Hybrid Config Validation")
    print("=" * 50)
    ok = validate_all()
    print("=" * 50)
    print("RESULT:", "✅ READY" if ok else "❌ FIX CONFIG DULU")
