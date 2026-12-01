# Perbaikan order Bitget UTA v3

## Error di log

1. `40034 Parameter cross does not exist` — `marginMode: "cross"` salah; harus `crossed`.
2. `40019 Parameter takeProfit cannot be empty` — CCXT mengirim key `takeProfit` kosong jika diberi string biasa.

## Solusi di `demo_phase7.py`

```bash
python apply_v3_order_fix.py
```

- `options.uta = True`
- `marginMode = crossed`
- **Entry limit saja** (post-only); **tidak** mengirim `takeProfit`/`stopLoss` string lewat CCXT
- TP/SL tetap di plan + `demo_state` → keluar dikelola bot (time-exit / rekonsiliasi)

## Uji

```bash
python bersihkan_ghost_demo.py --cancel --clear-state
python demo_phase7.py BTC LONG ENTRY SL TP 10 --send
python uji_demo.py --once --send-demo --refresh
```

## Rapihkan file

```bash
python rapihkan_repo.py
```

Memindah paper/phase6/tes/duplikat ke `archive/` (tidak dihapus).
