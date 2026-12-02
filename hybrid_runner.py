"""
hybrid_runner.py — Runner utama hybrid grid + trend.

Tidak mengubah uji_demo.py. Meng-import infrastruktur yang sudah ada:
  - bitget_orders.py  → order placement
  - grid_engine.py    → proposal grid
  - grid_state.py     → persistence grid
  - config.py         → kredensial + client
  - trade_costs.py    → fee calc
  - indikator.py      → (opsional) indikator

Mode:
  - DRY RUN (default): hitung sinyal & log, tidak kirim order
  - DEMO: kirim ke Bitget demo (paptrading:1)
  - LIVE: hanya via env HY_DRY_RUN=0 HY_DEMO=0 (hati-hati!)

Usage:
  python hybrid_runner.py --symbol BTCUSDT --once --dry-run
  python hybrid_runner.py --symbol BTCUSDT --loop --demo --interval 60
"""
import os
import sys
import json
import time
import argparse
from pathlib import Path
from datetime import datetime

import pandas as pd

from hybrid_config import HYBRID, validate_all
from hybrid_engine import (
    classify_regimes, TransitionManager, Module,
    KillSwitch,
)
from trend_module import (
    detect_trend_entry, check_trend_exit, update_trailing_stop,
)


STATE_FILE = Path('hybrid_state.json')


# ═══════════════════════════════════════════════════════════
# ADAPTERS — import defensif dari modul kamu
# ═══════════════════════════════════════════════════════════
def _load_bitget_client():
    """
    Coba beberapa kemungkinan interface dari repo kamu.
    Sesuaikan jika nama berbeda.
    """
    try:
        from config import get_client
        return get_client()
    except (ImportError, AttributeError):
        pass
    try:
        from bitget_orders import get_client
        return get_client()
    except (ImportError, AttributeError):
        pass
    try:
        import bitget_orders
        # Asumsi ada instance client global
        if hasattr(bitget_orders, 'client'):
            return bitget_orders.client
        raise AttributeError('bitget_orders.client tidak ada')
    except (ImportError, AttributeError) as e:
        print(f"[runner] ❌ Gagal load Bitget client: {e}")
        print("[runner] Cek: apakah config.py atau bitget_orders.py "
              "menyediakan fungsi get_client() / instance client?")
        sys.exit(1)


def _load_candles(client, symbol, granularity, limit):
    """Fetch candles. Sesuaikan jika fungsi berbeda di repo kamu."""
    try:
        from bitget_orders import get_candles
        raw = get_candles(client, symbol, granularity, limit)
    except (ImportError, AttributeError):
        # Fallback: panggil langsung via client
        try:
            raw = client.get_candles(symbol, granularity=granularity, limit=limit)
        except AttributeError:
            print("[runner] ❌ Fungsi get_candles tidak ditemukan")
            sys.exit(1)

    # Konversi ke DataFrame standar
    if isinstance(raw, pd.DataFrame):
        return raw
    df = pd.DataFrame(raw, columns=['ts', 'open', 'high', 'low', 'close', 'vol', 'quote'])
    df['ts'] = pd.to_datetime(df['ts'].astype(float), unit='ms')
    for c in ['open', 'high', 'low', 'close']:
        df[c] = df[c].astype(float)
    return df


def _place_order(client, symbol, side, pos_side, order_type, qty,
                 price=None, dry_run=True):
    """
    Wrapper order. Sesuaikan jika signature bitget_orders berbeda.
    side: 'buy' | 'sell'; pos_side: 'long' | 'short'
    """
    if dry_run:
        print(f"  [DRY] would place: {symbol} {side} {pos_side} "
              f"{order_type} qty={qty:.6f} px={price}")
        return {'dry_run': True}

    try:
        from bitget_orders import place_order
        return place_order(client, symbol=symbol, side=side,
                           pos_side=pos_side, order_type=order_type,
                           qty=qty, price=price)
    except (ImportError, AttributeError):
        # Fallback via client
        try:
            return client.place_order(symbol, side, pos_side,
                                       order_type, qty, price=price)
        except Exception as e:
            print(f"  ❌ Order gagal: {e}")
            return None


def _get_equity(client):
    """Ambil equity USDT. Sesuaikan jika fungsi berbeda."""
    try:
        from config import get_equity_usdt
        return get_equity_usdt(client)
    except (ImportError, AttributeError):
        pass
    try:
        accounts = client._request('GET', '/api/v3/account/accounts',
                                    {'category': 'USDT-FUTURES'})
        for acc in accounts:
            if acc.get('marginCoin') == 'USDT':
                return float(acc.get('available', 0)) + float(acc.get('frozen', 0))
    except Exception as e:
        print(f"[runner] WARN: gagal get equity: {e}")
    return HYBRID.get('initial_capital', 1000)  # fallback


# ═══════════════════════════════════════════════════════════
# STATE PERSISTENCE
# ═══════════════════════════════════════════════════════════
def load_state():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception as e:
            print(f"[state] WARN: gagal load state ({e}), start fresh")
    return {}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2, default=str))


# ═══════════════════════════════════════════════════════════
# MAIN LOOP — satu iterasi
# ═══════════════════════════════════════════════════════════
def run_once(client, symbol, state, cfg=HYBRID):
    """Satu siklus: fetch → regime → transition → action."""
    print(f"\n[{datetime.now():%H:%M:%S}] {symbol}")

    # 1. Fetch candles
    df = _load_candles(client, symbol, cfg['candle_granularity'], cfg['candle_limit'])
    if df is None or len(df) < cfg['warmup_bars']:
        print(f"  ⚠ Data kurang: {len(df) if df is not None else 0} bars")
        return state

    # 2. Regime
    df = classify_regimes(df, cfg)
    latest = df.iloc[-1]
    regime = latest['regime']
    bar_idx = len(df) - 1
    print(f"  Regime: {regime} | close={latest['close']:.2f} "
          f"| ADX={latest['adx']:.1f} | ATR%={latest['atr_pct']:.2f}")

    # 3. Transition
    tm = TransitionManager(cfg)
    tm.restore(state.get('transition'))

    killswitch = KillSwitch(
        state.get('killswitch', {}).get('peak_equity',
                                         cfg.get('initial_capital', 1000)),
        cfg)
    killswitch.restore(state.get('killswitch'))

    equity = _get_equity(client)
    if killswitch.update(equity):
        # Force close semua jika belum
        print("  🚨 HALTED — tidak ada order baru")
        state['transition'] = tm.snapshot()
        state['killswitch'] = killswitch.snapshot()
        return state

    action, module = tm.update(bar_idx, regime)
    print(f"  Transition: {action} → {module.value if module else 'none'}")

    # 4. Execusi berdasarkan action
    if action == 'DEACTIVATE':
        print(f"  ⛔ DEACTIVATE {module.value} — flatten semua posisi modul ini")
        # TODO: panggil cancel semua order grid + close posisi trend
        # Sesuaikan dengan fungsi kamu:
        try:
            from grid_state import cancel_all_orders
            cancel_all_orders(client, symbol)
        except (ImportError, AttributeError):
            print("  ⚠ cancel_all_orders tidak ditemukan — manual cleanup needed")

    elif action == 'ACTIVATE':
        if module == Module.TREND:
            from trend_module import detect_trend_entry
            sig = detect_trend_entry(df, regime, equity, cfg,
                                      max_leverage=cfg.get('leverage', 5))
            if sig.action in ('long', 'short'):
                side = 'buy' if sig.action == 'long' else 'sell'
                pos_side = sig.action
                print(f"  ✅ ACTIVATE TREND: {sig.action} qty={sig.qty:.6f} "
                      f"stop={sig.stop:.2f} reason={sig.reason}")
                _place_order(client, symbol, side, pos_side, 'market',
                             sig.qty, dry_run=cfg['dry_run'])
                state['trend'] = {
                    'side': sig.action, 'entry': latest['close'],
                    'qty': sig.qty, 'stop': sig.stop, 'opened_at': time.time(),
                }
        elif module == Module.GRID:
            print(f"  ✅ ACTIVATE GRID")
            try:
                from grid_engine import buat_proposal
                proposal = buat_proposal(df, cfg)
                print(f"     proposal: {len(proposal.get('levels', []))} levels")
                # TODO: place limit orders dari proposal
                # _place_grid_orders(client, symbol, proposal)
            except (ImportError, AttributeError) as e:
                print(f"  ⚠ grid_engine.buat_proposal: {e}")

    # 5. Cek exit trend (trailing stop / regime flip)
    trend = state.get('trend')
    if trend and tm.active == Module.TREND:
        should_exit, reason, exit_px = check_trend_exit(
            trend['side'], trend['entry'], trend['stop'],
            latest, regime, cfg)
        if should_exit:
            print(f"  🔴 TREND EXIT: {reason} @ {exit_px or 'market'}")
            side = 'sell' if trend['side'] == 'long' else 'buy'
            _place_order(client, symbol, side, trend['side'], 'market',
                         trend['qty'], dry_run=cfg['dry_run'])
            state.pop('trend', None)
        else:
            new_stop = update_trailing_stop(trend['side'], trend['stop'],
                                             latest, cfg)
            if new_stop != trend['stop']:
                trend['stop'] = new_stop
                print(f"  📈 trailing stop → {new_stop:.2f}")

    # 6. Simpan state
    state['transition'] = tm.snapshot()
    state['killswitch'] = killswitch.snapshot()
    state['last_run'] = datetime.now().isoformat()
    state['equity'] = equity
    save_state(state)
    return state


# ═══════════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════════
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--symbol', default='BTCUSDT')
    parser.add_argument('--once', action='store_true', help='Satu iterasi lalu keluar')
    parser.add_argument('--loop', action='store_true', help='Loop terus')
    parser.add_argument('--demo', action='store_true',
                        help='Kirim order ke demo (paptrading:1)')
    parser.add_argument('--dry-run', action='store_true',
                        help='Tidak kirim order (default jika tanpa --demo)')
    parser.add_argument('--interval', type=int, default=None,
                        help='Interval detik (override poll_interval_sec)')
    args = parser.parse_args()

    if not args.once and not args.loop:
        parser.error('Pilih --once atau --loop')

    # Override config dari CLI
    if args.demo:
        HYBRID['dry_run'] = False
        HYBRID['demo'] = True
    if args.dry_run:
        HYBRID['dry_run'] = True
    if args.interval:
        HYBRID['poll_interval_sec'] = args.interval

    print("=" * 60)
    print(" HYBRID GRID + TREND RUNNER")
    print("=" * 60)
    print(f"  Symbol   : {args.symbol}")
    print(f"  Dry run  : {HYBRID['dry_run']}")
    print(f"  Demo     : {HYBRID['demo']}")
    print(f"  Interval : {HYBRID['poll_interval_sec']}s")
    print(f"  Max DD   : {HYBRID['max_total_dd']:.1%}")
    print("=" * 60)

    if not validate_all():
        print("\n❌ Validasi gagal — fix config dulu")
        sys.exit(1)

    client = _load_bitget_client()
    state = load_state()

    if args.once:
        run_once(client, args.symbol, state)
        print("\n✅ Selesai (--once)")
    else:
        print(f"\n🔁 Loop mode, interval {HYBRID['poll_interval_sec']}s. Ctrl+C stop.")
        try:
            while True:
                try:
                    state = run_once(client, args.symbol, state)
                except Exception as e:
                    print(f"  ❌ Error iterasi: {e}")
                time.sleep(HYBRID['poll_interval_sec'])
        except KeyboardInterrupt:
            print("\n⏹  Dihentikan. State tersimpan di hybrid_state.json")


if __name__ == '__main__':
    main()
