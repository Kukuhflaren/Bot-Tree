#!/usr/bin/env python3
"""Perbaiki demo_phase7.py agar sesuai Bitget UTA API v3.

Error yang diperbaiki:
  code 40034 — Parameter cross does not exist

Penyebab: marginMode dikirim sebagai "cross" (v2).
UTA v3 memakai "crossed" | "isolated", atau field dihilangkan.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

p = Path("demo_phase7.py")
if not p.exists():
    sys.exit("demo_phase7.py tidak ditemukan")

t = p.read_text(encoding="utf-8")
if 'params["marginMode"] = "crossed"' in t and '"uta": True' in t:
    print("demo_phase7.py sudah memakai skema UTA v3.")
    raise SystemExit(0)

old1 = '''    exchange = ccxt.bitget({
        "apiKey": config.BITGET_API_KEY,
        "secret": config.BITGET_SECRET_KEY,
        "password": config.BITGET_PASSPHRASE,
        "enableRateLimit": True,
        "timeout": 20000,
        "options": {"defaultType": "swap"},
    })
'''
new1 = '''    exchange = ccxt.bitget({
        "apiKey": config.BITGET_API_KEY,
        "secret": config.BITGET_SECRET_KEY,
        "password": config.BITGET_PASSPHRASE,
        "enableRateLimit": True,
        "timeout": 20000,
        "options": {
            "defaultType": "swap",
            "uta": True,
        },
    })
'''
if old1 not in t:
    sys.exit("blok build_exchange tidak cocok — edit manual")
t = t.replace(old1, new1, 1)

t = t.replace('"marginMode": "cross",', '"marginMode": "crossed",')

old3 = '''    params = {
        "uta": True,
        "marginMode": plan["marginMode"],
        "posSide": plan["posSide"],
        "reduceOnly": plan["reduceOnly"],
        "postOnly": True,
        "takeProfitTriggerPrice": str(plan["takeProfitTriggerPrice"]),
        "stopLossTriggerPrice": str(plan["stopLossTriggerPrice"]),
        "triggerType": plan["triggerType"],
        "clientOid": plan["clientOid"],
    }
    result = ex.create_order(
        plan["symbol"], plan["orderType"], plan["side"],
        plan["amountContracts"], plan["price"], params,
    )
'''
new3 = '''    # UTA v3: marginMode = crossed|isolated (bukan "cross")
    # Preset TP/SL: takeProfit, stopLoss, tpTriggerBy, slTriggerBy
    params = {
        "uta": True,
        "posSide": plan["posSide"],
        "reduceOnly": bool(plan.get("reduceOnly") or False),
        "postOnly": True,
        "clientOid": plan["clientOid"],
        "takeProfit": str(plan["takeProfitTriggerPrice"]),
        "stopLoss": str(plan["stopLossTriggerPrice"]),
        "tpTriggerBy": "mark",
        "slTriggerBy": "mark",
    }
    mm = str(plan.get("marginMode") or "crossed").lower()
    if mm in ("cross", "crossed"):
        params["marginMode"] = "crossed"
    elif mm == "isolated":
        params["marginMode"] = "isolated"

    result = ex.create_order(
        plan["symbol"], plan["orderType"], plan["side"],
        plan["amountContracts"], plan["price"], params,
    )
'''
if old3 not in t:
    sys.exit("blok send_demo_order params tidak cocok — edit manual")
t = t.replace(old3, new3, 1)

try:
    ast.parse(t)
except SyntaxError as exc:
    sys.exit(f"syntax error setelah patch: {exc}")

p.write_text(t, encoding="utf-8")
print("OK — demo_phase7.py diperbaiki untuk Bitget UTA v3.")
print("Uji: python demo_phase7.py BTC LONG <entry> <sl> <tp> 10 --send")
