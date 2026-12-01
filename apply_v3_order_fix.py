#!/usr/bin/env python3
"""Perbaiki demo_phase7.py untuk Bitget UTA API v3.

Masalah dari log:
  40034 Parameter cross does not exist  -> marginMode harus crossed
  40019 Parameter takeProfit cannot be empty -> CCXT mengosongkan string takeProfit

Solusi:
  - marginMode = crossed
  - options.uta = True
  - ENTRY order tanpa preset takeProfit/stopLoss lewat CCXT
  - TP/SL tetap di plan; runner Demo mengelola keluar (bot-managed)
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

p = Path("demo_phase7.py")
if not p.exists():
    sys.exit("demo_phase7.py tidak ditemukan")

t = p.read_text(encoding="utf-8")
if "botManagedTp" in t and '"marginMode": "crossed"' in t:
    print("demo_phase7.py sudah memakai perbaikan UTA v3 (entry-only + crossed).")
    raise SystemExit(0)

t = t.replace(
    '"options": {"defaultType": "swap"},',
    '"options": {"defaultType": "swap", "uta": True},',
)
t = t.replace('"marginMode": "cross",', '"marginMode": "crossed",')

pat = re.compile(
    r"    params = \{[\s\S]*?result = ex\.create_order\(\n"
    r"        plan\[\"symbol\"\], plan\[\"orderType\"\], plan\[\"side\"\],\n"
    r"        plan\[\"amountContracts\"\], plan\[\"price\"\], params,\n"
    r"    \)\n"
    r"    return \{\*\*result, \"executionGuard\": guard\}\n"
)
new_block = """    # UTA v3: jangan kirim takeProfit/stopLoss string lewat CCXT (sering kosong -> 40019).
    # Entry limit post-only; TP/SL dikelola bot dari plan/demo_state.
    tp = float(plan["takeProfitTriggerPrice"])
    sl = float(plan["stopLossTriggerPrice"])
    if tp <= 0 or sl <= 0:
        raise RuntimeError("TP/SL plan tidak valid; order dibatalkan")

    params = {
        "uta": True,
        "posSide": plan["posSide"],
        "reduceOnly": False,
        "postOnly": True,
        "clientOid": plan["clientOid"],
        "marginMode": "crossed",
    }
    result = ex.create_order(
        plan["symbol"], plan["orderType"], plan["side"],
        plan["amountContracts"], plan["price"], params,
    )
    return {
        **result,
        "executionGuard": guard,
        "botManagedTp": tp,
        "botManagedSl": sl,
        "presetTpSlOnExchange": False,
    }
"""
m = pat.search(t)
if not m:
    sys.exit("blok params/create_order tidak ditemukan — edit manual demo_phase7.py")
t = t[: m.start()] + new_block + t[m.end() :]

try:
    ast.parse(t)
except SyntaxError as exc:
    sys.exit(f"syntax error: {exc}")

p.write_text(t, encoding="utf-8")
print("OK — demo_phase7.py: crossed + entry tanpa takeProfit string (hindari 40019).")
print("Uji: python demo_phase7.py BTC LONG <entry> <sl> <tp> 10 --send")
