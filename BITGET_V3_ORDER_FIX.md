# Perbaikan order Bitget UTA v3 + hapus Paper

## Error log
- `40034 Parameter cross does not exist` → marginMode harus `crossed`
- `40019 Parameter takeProfit cannot be empty` → CCXT mengosongkan string takeProfit

## Perbaikan `demo_phase7.py`
Kirim order lewat endpoint UTA native (`privateUtaPostTradePlaceOrder`) dengan body:
- marginMode=crossed
- takeProfit / stopLoss / tpTriggerBy=mark / slTriggerBy=mark (string harga terisi)

Fallback: entry-only `create_order`, lalu coba `place-strategy-order` type=tpsl.

## Paper dihilangkan
- `paper.py`, `paper_phase6.py`, `paper_trades.jsonl` dihapus dari root
- `demo_journal.py` + `demo_metrics.py` menggantikan util journal
- `paper_journal.py` / `paper_metrics.py` hanya shim ke demo_*

## Uji
```bash
git pull origin main
python bersihkan_ghost_demo.py --cancel --clear-state
python demo_phase7.py BTC LONG ENTRY SL TP 10 --send
python uji_demo.py --once --send-demo --refresh
```
