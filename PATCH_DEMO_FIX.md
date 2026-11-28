# Perbaikan order Demo (28 Nov 2026)

## Yang sudah di `main`

| File | Fungsi |
|------|--------|
| `risk.py` | `adjust_notional_for_exchange_min` — naikkan notional ke min bursa×1.2, hard cap |
| `bitget_orders.py` | `is_swap_future_market`, `resolve_symbol_market` — hanya futures/swap |
| `config.py` | `DEMO_NOTIONAL_MIN_MULT=1.2`, `DEMO_NOTIONAL_CAP_PCT=50` |
| `env.example` | contoh key baru |
| `apply_demo_fix.py` | patch `uji_demo_unified.py` di mesin kamu |

## Pulihkan + patch `uji_demo_unified.py` (WAJIB)

File runner sempat rusak di remote. Di Termux:

```bash
cd ~/Bot-Tree
git pull origin main

# Ambil versi sehat terakhir sebelum koreksi hari ini
git show a4b14f8:uji_demo_unified.py > uji_demo_unified.py

# Terapkan 3 perbaikan: future prefilter, auto-bump notional, soft-skip AI
python apply_demo_fix.py

# Cek
python -c "import ast; ast.parse(open('uji_demo_unified.py',encoding='utf-8').read()); print('syntax OK')"
grep -n "demo_tradable_future\|notional_siap_demo\|bitget_orders" uji_demo_unified.py | head
```

## .env disarankan sebelum uji ulang

```env
DEMO_NOTIONAL_MIN_MULT=1.2
DEMO_NOTIONAL_CAP_PCT=50
# contoh biar notional >= 5 USDT tanpa hanya andalkan bump:
# RISK_PER_SETUP_PCT=15   # 40*0.15*4 = 24 USDT
USE_AI=off
```

## Uji

```bash
python uji_demo_unified.py --once --send-demo
```

Harapan log:
- `Lewati X: bukan future/swap` untuk saham/token non-Demo
- `Notional auto-bump ...` bila risk < min bursa
- atau `Demo ORDER terkirim` / bukan hanya `below minimum 5.0 USDT`
