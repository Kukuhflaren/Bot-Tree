# Perbaikan order Bitget UTA v3

## Akar masalah (dari log_sesi.txt)

```
ExchangeError: bitget {"code":"40034","msg":"Parameter cross does not exist"}
```

Indikator / penyaring / sinyal **OK**. Order Demo gagal di `create_order`.

## Penyebab

`demo_phase7.send_demo_order` mengirim:

```json
"marginMode": "cross"
```

Di **Bitget UTA API v3** nilai yang sah adalah:

- `crossed` (full margin)
- `isolated`

Bukan `cross` (itu gaya v2 / CCXT klasik).

Dokumentasi migrasi UTA juga menekankan field order v3 memakai `category`, `posSide`, `qty`, dan preset TP/SL bernama `takeProfit` / `stopLoss`.

## Perbaikan di `demo_phase7.py`

1. `options.uta = True` pada client CCXT
2. `marginMode` → `crossed` (mapping otomatis dari `cross`)
3. Preset TP/SL: `takeProfit`, `stopLoss`, `tpTriggerBy=mark`, `slTriggerBy=mark`

## Uji setelah pull

```bash
git pull origin main
python bersihkan_ghost_demo.py --cancel --clear-state
python demo_phase7.py BTC LONG 90000 89000 92000 10 --send
# atau
python uji_demo.py --once --send-demo --refresh
```

Harapan: tidak ada lagi `40034` / `Parameter cross does not exist`.

## Paper

Jalur Demo tidak memerlukan Paper/Phase 6. Jalankan:

```bash
python apply_strip_paper.py
```

agar `uji_demo_unified.py` tidak memanggil paper.
