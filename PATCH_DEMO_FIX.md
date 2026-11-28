# Perbaikan Demo (wajib baca)

## Status modul di main

| File | Status |
|------|--------|
| `risk.py` | auto-bump notional + hard cap |
| `bitget_orders.py` | `is_swap_future_market`, `resolve_symbol_market` |
| `config.py` / `env.example` | `DEMO_NOTIONAL_MIN_MULT`, `DEMO_NOTIONAL_CAP_PCT` |
| `apply_demo_fix.py` | patcher alternatif |
| `uji_demo_unified.py.part1` + `.part2` | file penuh dipecah |

## Cara merakit uji_demo_unified.py di Termux

```bash
cd ~/Bot-Tree
git pull origin main
sh assemble_uji.sh
# atau:
# cat uji_demo_unified.py.part1 uji_demo_unified.py.part2 > uji_demo_unified.py
```

## Uji singkat

```bash
python -c "import config,risk; print(risk.ringkasan_size())"
python uji_demo_unified.py --once --send-demo
```

Harus muncul `Notional auto-bump` (jika perlu) atau order Demo, bukan hanya min 5 USDT reject.
