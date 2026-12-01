# Demo tanpa Paper

Ya — **uji Demo tidak perlu Paper/Phase 6**.

Paper = simulasi lokal (`state.json`, `paper_trades.jsonl`).  
Demo = order ke Bitget Demo API (`demo_test_state.json`, `demo_test_trades.jsonl`).

Menggabungkan keduanya di satu loop membuat data tidak sinkron.

## Cara uji Demo murni

```bash
python uji_demo.py --once --send-demo --refresh
# atau
python uji_demo_unified.py --once --send-demo --refresh
```

Pipeline:
1. cek_koneksi → penyaring → cek_risk_universe → cek_kelayakan → signal_engine
2. Rekonsiliasi posisi/order Demo
3. Prefilter simbol **future/swap** di `exchange.markets`
4. Auto-bump notional bila di bawah min bursa
5. Kirim order Demo (jika `--send-demo`)

**Tidak dijalankan:** `paper.py`, `paper_phase6`, `tes_paper_*`, scanner paper.

## File paper di repo

Modul `paper*.py` masih ada untuk simulasi lokal terpisah, tetapi **tidak dipanggil** dari runner Demo.
