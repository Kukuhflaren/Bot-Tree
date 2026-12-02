# Bot-Tree

Bot **hybrid grid + trend** untuk futures USDT **Bitget UTA** (API v3), fokus **Demo**.

Bot membaca kondisi pasar (regime), lalu memilih modul yang aktif:

| Regime | Modul | Perilaku |
|--------|-------|----------|
| `RANGE` | **GRID** | grid netral otomatis (limit post-only, order pasangan setelah fill) |
| `TREND_UP` / `TREND_DOWN` | **TREND** | entri searah tren, trailing stop ATR |
| `HIGH_VOL` | **FLAT** | tidak ada modul aktif, posisi ditutup |

> **Status:** logika sudah diuji **offline** (exchange tiruan + candle sintetis). **Belum terbukti di Bitget Demo asli**,
> terutama format order native UTA dan `fetch_order`. Belum ada bukti edge setelah fee dan slippage.
> Ini eksperimen, bukan nasihat keuangan. Live tidak diaktifkan di runner.

---

## Arsitektur

```text
hybrid_runner.py  (poll tiap HY_POLL detik)
  ├─ candle TERTUTUP -> hybrid_engine.classify_regimes (ADX/ATR/EMA + hysteresis)
  ├─ TransitionManager: EXIT instan, ENTER butuh N bar konfirmasi + cooldown
  │     (dihitung per candle tertutup, bukan per poll)
  ├─ KillSwitch (max drawdown) + batas rugi harian -> stop semua + tutup posisi
  ├─ GRID  -> grid_engine / grid_manager / grid_health
  └─ TREND -> trend_module + order market UTA (hybrid_exec)
```

### Tiga loop grid

| Loop | Interval | Tugas |
|------|----------|-------|
| **A: sesi** | 15–60 menit | candle 5m, klasifikasi tren + ATR + swing, putuskan `init` / `stop` / `restart` / diam. Tidak mikro-manage fill |
| **B: engine** | 15–60 detik | rekonsiliasi order, fill -> pasang order pasangan, harga tembus range + buffer ATR -> cancel semua, tutup posisi, stop |
| **C: kesehatan** | tiap N step B | kill switch, max daily loss, ghost order, level tersangkut, kegagalan place/pair (semua di-log) |

Di mode hybrid, keputusan Loop A diambil oleh `TransitionManager`. `grid_manager.py` menjalankan Loop A+B+C sendiri tanpa hybrid.

### Aturan grid

- Satu garis harga = maksimal satu order. Fill BUY di garis `i` -> SELL (close, `reduceOnly`) di garis `i+1`. Fill SELL di garis `i` -> BUY di garis `i-1`.
- Setelah order close terisi, order pembuka dipasang lagi di garis asal.
- Fill **diverifikasi** lewat `fetch_order`. Kegagalan fetch tidak pernah dianggap fill.
- Mode hedge: setiap order membawa `posSide` leg yang benar. Atur `GRID_POS_MODE=hedge|oneway` sesuai akun.
- **Fee-aware:** jumlah level otomatis dikurangi bila jarak level < `trade_costs.min_grid_spacing_pct()` atau notional per level < minimum bursa (`bitget_orders`) / `risk.hard_cap_notional`.

---

## Struktur file

```text
Bot-Tree/
├── hybrid_runner.py     # entrypoint hybrid (regime -> GRID/TREND/FLAT)
├── hybrid_engine.py     # regime classifier, TransitionManager, KillSwitch
├── hybrid_config.py     # parameter hybrid (HY_*) + validasi fee-awareness
├── hybrid_exec.py       # adapter ke config/data_pasar/demo_phase7/bitget_orders/risk/trade_costs
├── trend_module.py      # sinyal trend, sizing, trailing stop (tanpa order)
├── grid_manager.py      # entrypoint grid mandiri: Loop A + B + C, --status, --stop
├── grid_engine.py       # state machine grid, order, flatten, ghost sweep
├── grid_health.py       # Loop C
├── grid_state.py        # simpan/muat grid_session.json + log_event
├── config.py            # semua pengaturan dari .env
├── env.example          # salin -> .env
├── indikator.py         # tren, ATR, ADX, swing, range
├── data_pasar.py        # candle publik
├── risk.py              # sizing, hard cap notional
├── trade_costs.py       # fee roundtrip, spacing minimum, biaya order book
├── bitget_orders.py     # resolve simbol, cek swap, minimum notional
├── demo_phase7.py       # guard konfigurasi Demo, exchange Demo, uji 1 order
├── penyaring.py / universe.py   # filter universe (opsional, belum tersambung ke Loop A)
├── cek_koneksi.py       # tes koneksi (hanya baca)
├── watchlist.json
└── archive/             # skrip, data, dan dokumen lama (tidak dihapus)
```

---

## Persyaratan

- Python 3.10+, `requirements.txt`: `ccxt`, `python-dotenv`, `pandas`, `requests`
- Akun Bitget **UTA Demo**, API key baca + trade (**tanpa** withdraw)
- Jangan commit `.env` atau API key

## Instalasi

### Termux (Android)

```bash
pkg update && pkg upgrade -y
pkg install python git nano python-cryptography -y
git clone https://github.com/Kukuhflaren/Bot-Tree.git && cd Bot-Tree
python -m venv --system-site-packages venv
source venv/bin/activate
pip install --no-deps ccxt
pip install python-dotenv certifi requests aiohttp yarl typing_extensions pandas
cp env.example .env
nano .env
```

### Windows (CMD)

```bat
cd /d "path\to\Bot-Tree"
py -3.12 -m venv venv
call venv\Scripts\activate.bat
pip install -r requirements.txt
copy env.example .env
notepad .env
```

---

## Konfigurasi `.env`

Salin dari `env.example`. Parameter strategi hanya lewat `.env` (dibaca `config.py` dan `hybrid_config.py`).

Syarat agar order Demo boleh dikirim (`demo_phase7._demo_config_ok`):

```dotenv
MODE=demo
DRY_RUN=off
DEMO_API=on
DEMO_CONFIRM=UJI_DEMO_SAYA_PAHAM
BITGET_API_KEY=
BITGET_SECRET_KEY=
BITGET_PASSPHRASE=
BITGET_UTA=on
```

| Kelompok | Variabel | Default |
|----------|----------|---------|
| Modal | `MODAL_DEMO_USDT`, `LEVERAGE` | `40`, `10` |
| Notional | `DEMO_NOTIONAL_MIN_MULT`, `DEMO_NOTIONAL_CAP_PCT`, `DEMO_MIN_NOTIONAL_USDT` | `1.2`, `50`, `10` |
| Biaya | `DEMO_MAKER_FEE_BPS`, `DEMO_TAKER_FEE_BPS`, `DEMO_MIN_NET_BPS` | `6`, `6`, `15` |
| Grid | `GRID_COUNT`, `GRID_RANGE_PCT`, `GRID_BREAK_ATR`, `GRID_FLATTEN_ON_BREAK`, `GRID_POS_MODE`, `GRID_INVESTMENT_USDT` | `10`, `2.0`, `0.5`, `on`, `hedge`, `40` |
| Loop grid | `GRID_LOOP_INTERVAL_SEC`, `GRID_SESSION_INTERVAL_SEC`, `GRID_COOLDOWN_MIN`, `GRID_MIN_SESSION_MIN`, `GRID_HEALTH_EVERY`, `GRID_MAX_CONSEC_ERRORS` | `30`, `900`, `30`, `30`, `2`, `5` |
| Pengaman | `KILL_SWITCH`, `MAX_DAILY_LOSS_USDT` | `off`, `2` |
| Hybrid | `HY_ADX_TREND`, `HY_ADX_RANGE`, `HY_ATR_HIGH`, `HY_ATR_RESTORE`, `HY_CONFIRM`, `HY_COOLDOWN` | `25`, `20`, `0.85`, `0.70`, `3`, `6` |
| Hybrid grid/trend | `HY_GRID_LEVELS`, `HY_GRID_SPACING`, `HY_EMA_FAST`, `HY_EMA_SLOW`, `HY_ATR_STOP`, `HY_TRAIL_ATR`, `HY_RISK_TREND`, `HY_LEVERAGE` | `5`, `0.012`, `20`, `50`, `2.5`, `3.0`, `0.008`, `5` |
| Hybrid proteksi | `HY_MAX_DD`, `HY_DAILY_DD`, `HY_POLL`, `HY_GRANULARITY`, `HY_DRY_RUN` | `0.20`, `0.05`, `60`, `15m`, `1` |

> `HY_ATR_HIGH=0.85` berarti `HIGH_VOL` aktif sekitar 15% waktu (persentil), dan tiap kali itu grid ditutup.
> Pertimbangkan 0.92–0.95 setelah mengukur lewat dry-run.

---

## Langkah menjalankan

Jalankan dari folder project dengan venv aktif.

```bash
# 1. koneksi (hanya baca)
python cek_koneksi.py

# 2. validasi konfigurasi hybrid + fee-awareness
python hybrid_config.py

# 3. dry-run hybrid: hitung regime dan keputusan, TANPA order
python hybrid_runner.py --symbol BTC --once --dry-run

# 4. (opsional) uji 1 order Demo manual, ganti angka dengan harga nyata
python demo_phase7.py BTC LONG ENTRY SL TP NOTIONAL --send

# 5. hybrid ke Demo
python hybrid_runner.py --symbol BTC --loop --demo --interval 60

# atau grid saja (Loop A + B + C)
python grid_manager.py --decide-only --symbol BTC   # lihat keputusan Loop A
python grid_manager.py --run --symbol BTC
python grid_manager.py --status
python grid_manager.py --stop                        # cancel order + tutup posisi + stop sesi
```

`Ctrl+C` hanya menghentikan proses lokal. **Order grid tetap ada di exchange**; gunakan `grid_manager.py --stop`.

### File runtime (tidak di-commit)

| File | Isi |
|------|-----|
| `grid_session.json` | state sesi grid (level, status, inventory, PnL) |
| `grid_log.jsonl` | log kejadian: `fill`, `cycle_selesai`, `place_gagal`, `health`, `ghost_order`, `grid_stop`, dst. |
| `hybrid_state.json` | transisi, kill switch, posisi trend, hari berjalan |

---

## Troubleshooting

| Gejala | Penyebab umum | Perbaikan |
|--------|---------------|-----------|
| `Konfigurasi Demo ditolak` | syarat Demo di atas belum lengkap | lengkapi `.env` |
| `place_gagal` di `grid_log.jsonl` | format order native UTA ditolak | baca pesan `native:` dan `ccxt:` di log, kirim ke pengembang |
| `range terlalu sempit ... fee-aware` | jarak level < biaya | lebarkan range / kurangi level / cek `DEMO_*_FEE_BPS` |
| `modal terlalu kecil` | notional per level < minimum bursa | naikkan `GRID_INVESTMENT_USDT` atau `LEVERAGE`, kurangi `GRID_COUNT` |
| `error_step` beruntun lalu sesi ERROR | jaringan/API gagal berulang | cek koneksi; sesi dibersihkan otomatis |
| posisi `hedge` salah | `GRID_POS_MODE` tidak sama dengan akun | samakan dengan mode posisi akun Bitget |
| `ghost_order` | order grid di exchange tidak ada di state | dibatalkan otomatis oleh Loop C |

---

## Pengujian dan batasan

Diuji dengan exchange tiruan: siklus grid netral/long/short, error API tidak jadi fill palsu, range break + tutup posisi,
inventory state sama dengan posisi exchange, transisi hybrid per bar, kill switch tetap berlaku setelah halt.

Belum diuji: order dan `fetch_order` di Bitget Demo asli, perilaku saat partial fill, funding, dan edge setelah biaya.
Jalankan sesi kecil di Demo dan periksa `grid_log.jsonl` sebelum percaya hasilnya.

## Menuju Live

Belum didukung runner. Baru dipertimbangkan setelah Demo stabil (order masuk, cancel, tutup posisi, rekonsiliasi):
API key live tanpa withdraw, `MODE=live` + `LIVE_CONFIRM`, modal kecil.

## Arsip

Skrip scalping/Trend-Grid lama (`uji_demo*.py`, `signal_engine.py`, `grid_runner.py` lama), data contoh, backup, dan dokumen fase
ada di [`archive/`](archive/README.md). Tidak dihapus dan jalur aktif tidak bergantung padanya.

## Peringatan

- Eksperimen, bukan nasihat keuangan.
- Demo bukan Live. Fee, funding, dan slippage bisa menghapus edge uji singkat.
- Jangan commit `.env` atau API key. Jangan aktifkan izin withdraw.
