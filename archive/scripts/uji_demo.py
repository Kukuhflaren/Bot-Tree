#!/usr/bin/env python3
"""Uji Demo Bitget murni — tanpa Paper / Phase 6.

Ini alias ke uji_demo_unified.py (setelah dibersihkan dari paper).
State & journal Demo terpisah dari paper:

  demo_test_state.json
  demo_test_trades.jsonl

Pakai:
  python uji_demo.py --once
  python uji_demo.py --once --send-demo
  python uji_demo.py --days 14 --interval 300 --send-demo --refresh
"""
from __future__ import annotations

from uji_demo_unified import main

if __name__ == "__main__":
    raise SystemExit(main())
