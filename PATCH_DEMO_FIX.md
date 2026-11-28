# Demo fix (uji_demo_unified)

File `uji_demo_unified.py` di mesin lokal sudah diubah. Ringkasan perubahan yang harus ada setelah `git pull`:

1. `import bitget_orders`
2. `pipeline_awal`: AI dilewati total bila `USE_AI=off` / tanpa `--pakai-ai` (bukan gagal)
3. `demo_tradable_future()` — hanya simbol di `exchange.markets` dengan type swap/future
4. `notional_siap_demo()` — auto-bump `max(risk, min_bursa×DEMO_NOTIONAL_MIN_MULT)` + hard cap
5. Loop order Demo memakai (3) dan (4) sebelum `demo_phase7.preflight`

Modul pendukung sudah di-push:
- `risk.py` — `adjust_notional_for_exchange_min`, `hard_cap_notional`
- `bitget_orders.py` — `is_swap_future_market`, `resolve_symbol_market`
- `config.py` / `env.example` — `DEMO_NOTIONAL_MIN_MULT`, `DEMO_NOTIONAL_CAP_PCT`

Setelah pull, salin `uji_demo_unified.py` dari rilis lokal atau minta push ulang file ini bila belum ter-update di remote.
