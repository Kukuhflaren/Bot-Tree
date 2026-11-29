# Bot-Tree

Bot sinyal dan eksperimen trading futures USDT Bitget UTA. Strategi utama: **Trend Grid Sederhana** — long/short grid saat tren jelas (bullish/bearish), mode **netral** (range trade) saat sideways dengan range cukup lebar; grid berupa deret aritmatika otomatis berbasis ATR, satu SL untuk seluruh grid, dan filter Net RR setelah fee.

> **Status:** gunakan paper dan Demo saja. Eksekusi Live belum tersedia. Belum ada bukti bahwa strategi menghasilkan edge setelah biaya dan slippage; hasil uji singkat bukan jaminan keuntungan atau nasihat keuangan.

## Fitur bot

- Penyaring universe berdasarkan volume, watchlist, blacklist, dan batas perubahan harga.
- Klasifikasi: **bullish** (HH+HL, EMA9>EMA21, ADX ≥ `ADX_TREND_MIN`), **bearish** (LH+LL, EMA9<EMA21, ADX kuat), **sideways** (tidak ada tren dan ADX < `ADX_SIDEWAYS_MAX`). Kondisi campur (tren ambigu, ADX tinggi) di-skip.
- **Grid deret aritmatika otomatis:** `jarak = GRID_SPACING_ATR × ATR`; long: `level_k = HL + (k+0.5)×jarak` (di bawah harga), short: `level_k = HH − (k+0.5)×jarak` (di atas harga). Jumlah level mengikuti jarak ATR (dalam `NEAR_ATR_MULT`×ATR dari harga); `GRID_MAX_LEVELS` hanya batas pengaman.
- **Mode netral (sideways):** range = swing tertinggi/terendah dalam `SIDEWAYS_LOOKBACK` candle (minimal `SIDEWAYS_MIN_SWINGS` puncak & lembah, lebar ≥ `SIDEWAYS_RANGE_MIN_ATR`×ATR). Harga di bawah tengah range → long grid (TP di tengah/`SIDEWAYS_TP`), di atas tengah → short grid. Matikan dengan `SIDEWAYS_ENABLED=off`.
- Satu SL untuk seluruh grid: `HL − SL_BUFFER_ATR×ATR` (long) / `HH + SL_BUFFER_ATR×ATR` (short). TP tren di HH (long) / HL (short).
- Syarat masuk memakai **Net RR setelah fee**: `(Reward% − fee) / (Risk% + fee) ≥ RR_MIN`, dan risk antara `RISK_ATR_MIN`–`RISK_ATR_MAX` × ATR.
- Risk gate: batas posisi terbuka, rugi harian, rugi beruntun, kill switch.
- Keluar: TP, SL (struktur rusak), **time exit** posisi terisi (`MAX_HOLD_HOURS`), candle ekstrem melawan arah. **Limit yang belum terisi** dibatalkan otomatis: kedaluwarsa (`PENDING_TTL_MINUTES`), harga menjauh (`PENDING_CANCEL_ATR`×ATR), atau TP lewat tanpa fill.
- Runner Demo: order yang ditolak jelas oleh exchange tidak meninggalkan entri; entri tanpa bukti di Bitget (ghost order) dibersihkan otomatis setelah `DEMO_GHOST_GRACE_SECONDS`; simbol yang tidak ada di market Demo dilewati.
- `scanner.py` hanya simulasi **paper** (tidak mengirim order ke Bitget). Order ke akun Demo dikirim oleh `uji_demo_unified.py --send-demo`.
- Simulasi paper dengan trade-through, partial fill, slippage, fee estimasi, TP/SL, dan state.
- Signal engine formula-only; AI opsional.

## Pengaturan

Semua pengaturan strategi ada di **`config.py`** sebagai nilai default (bagian "Strategi", "Pengaman", dst.). `.env` dipakai untuk rahasia (API key, passphrase, token) dan mode, dan juga bisa **menimpa** pengaturan apa pun: tambahkan baris `NAMA=nilai` di `.env`. Lihat nilai aktif dengan `python config.py`.

## Troubleshooting: ghost order / entry tidak masuk

- `python paper.py --status` menampilkan posisi paper. Jika ada posisi `filled=0` yang menggantung, jalankan `python paper.py --bersihkan` (hanya membatalkan yang belum terisi, tanpa PnL).
- `reset_demo_data.py` hanya mereset state runner Demo (`demo_test_state.json`), **bukan** `state.json` milik paper/scanner. Untuk `state.json` pakai `python paper.py --reset --ya`.
- **Tidak ada order di Bitget Demo padahal paper jalan:** jalankan `python cek_demo_siap.py` (tidak mengirim order). Ia menunjukkan per sinyal: ada/tidak di market Demo, ukuran order vs minimum bursa (5 USDT), dan alasan preflight menolak (spread, depth order book, funding, net bps). Penyebab umum: order di bawah minimum bursa (otomatis dinaikkan: `max(order, min bursa × DEMO_NOTIONAL_MIN_MULT)` selama ≤ `DEMO_NOTIONAL_CAP_PCT`% dari modal × leverage), token tidak ada di market Demo (universe otomatis dibatasi bila `DEMO_UNIVERSE_ONLY=on`), order book Demo tipis.
- Entri Demo yang tertahan karena status submit "tidak pasti" dibersihkan otomatis bila Bitget tidak punya order/posisi untuk `client_oid` itu.

## Struktur folder

```text
Bot-Tree/
├── config.py              # baca semua parameter dari .env
├── env.example            # contoh konfigurasi (salin ke .env)
├── indikator.py           # klasifikasi tren + grid ATR
├── penilai_ai.py          # rencana TP/SL, gate, snapshot
├── signal_engine.py       # pipeline → signal.json
├── penyaring.py           # universe → daftar_40.json
├── universe.py            # helper daftar_40 / watchlist
├── data_pasar.py          # candle & exchange publik
├── paper.py               # simulasi paper
├── scanner.py             # siklus paper berulang
├── state.py / state.json  # state bot
├── risk.py                # risk gate
├── bitget_orders.py       # sizing / order helper Bitget
├── trade_costs.py         # fee & biaya
├── cek_koneksi.py         # tes koneksi (tanpa order)
├── cek_risk_universe.py   # cek risk + universe
├── demo_phase7.py         # uji order Demo satu setup
├── uji_paper_demo.py      # preflight paper/demo
├── uji_demo_unified.py    # loop Demo terpadu
├── reset_demo_data.py     # reset state Demo (aman)
├── dashboard_server.py    # dashboard web (opsional)
├── watchlist.json
├── requirements.txt
├── docs/phases/           # dokumentasi tahap lama
├── archive/               # tes & skrip lama (tidak dihapus)
└── Website/
```

## Persyaratan

- Python 3.10 atau lebih baru.
- Paket di `requirements.txt`: `ccxt`, `python-dotenv`, `pandas`, `requests`.
- Windows 10/11 (CMD) atau Termux Android.
- Akun Bitget **UTA Demo** — API key dengan izin baca + trade saja (jangan aktifkan withdraw).
- Jangan menaruh API key di source code atau commit `.env`.

## Instalasi

### Windows (CMD)

```bat
cd /d "D:\Projek Aplikasi Ipeh\Bot Tree"
py -3.12 -m venv venv
call venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt
copy env.example .env
notepad .env
```

### Termux (Android)

```bash
pkg update && pkg upgrade -y
pkg install python git nano python-cryptography -y
cd ~
# git clone https://github.com/Kukuhflaren/Bot-Tree.git
cd Bot-Tree
python -m venv --system-site-packages venv
source venv/bin/activate
pip install --no-deps ccxt
pip install python-dotenv certifi requests aiohttp yarl typing_extensions
cp env.example .env
nano .env
termux-wake-lock
script -f log_sesi.txt

# 1. Pastikan gate baru sudah aktif
python signal_engine.py

# 2. Cek tidak ada lagi gate "macd", "trend_30m", "near_sr", "vwap"
python -c "import json; s=json.load(open('signal.json')); print(s.get('rejection_counts'))"

# 3. Cek kelayakan dan risk ATR
python cek_risk_universe.py
python cek_kelayakan.py

# 4. Jalankan paper satu siklus
python paper.py

# 5. Baru jalankan loop penuh
./loop_otomatis.sh

done 
exit
```

Verifikasi:

```bash
python -c "import ccxt, requests, dotenv; print('dependensi OK')"
```

## Konfigurasi `.env` (strategi baru)

Salin dari `env.example`. Parameter penting:

| Kelompok | Variabel | Default |
|---|---|---|
| Mode | `MODE` | `demo` atau `paper` |
| Timeframe | `CANDLE_TIMEFRAME` | `5m` |
| Modal | `MODAL_DEMO_USDT` | `40` |
| Leverage | `LEVERAGE` | `4` |
| Risk | `RISK_PER_SETUP_PCT` | `2.5` |
| Tren | `ADX_PERIOD`, `ADX_TREND_MIN` | `14`, `20` |
| Range | `RANGE_MIN_ATR`, `SIDEWAYS_RANGE_MIN_ATR` | `2.0`, `3.0` |
| Grid | `GRID_SPACING_ATR`, `GRID_MAX_LEVELS` | `0.5`, `8` |
| SL | `SL_BUFFER_ATR` | `0.4` |
| Fee & RR | `FEE_ROUNDTRIP_PCT`, `RR_MIN` | `0.12`, `1.0` |
| Risk ATR | `RISK_ATR_MIN`, `RISK_ATR_MAX` | `1.0`, `2.5` |
| Candle ekstrem | `EXTREME_BODY_ATR` | `2.5` |
| Hold | `MAX_HOLD_HOURS`, `PENDING_TTL_MINUTES` | `5`, `60` |

Catatan: `dashboard_config.json` (lokal) bisa menimpa timeframe saat scanner dijalankan lewat dashboard. Hapus file itu atau ubah timeframe lewat dashboard bila ingin selalu mengikuti `.env`.

---

## Langkah menjalankan (Paper → Demo)

Jalankan dari folder project dengan **venv aktif**.

### Langkah 0 — Siapkan `.env`

Isi kredensial **Demo** saja (bukan Live):

```dotenv
MODE=demo
DRY_RUN=off
DEMO_API=on
DEMO_CONFIRM=UJI_DEMO_SAYA_PAHAM
DEMO_LOOP_EXECUTION_VERIFIED=off
BITGET_API_KEY=<Demo API key>
BITGET_SECRET_KEY=<Demo secret>
BITGET_PASSPHRASE=<Demo passphrase>
BITGET_UTA=on
CANDLE_TIMEFRAME=5m
```

`DEMO_LOOP_EXECUTION_VERIFIED` biarkan `off` sampai uji manual order selesai.

---

### Langkah 1 — Cek koneksi

Memeriksa ticker publik dan saldo (jika key terisi). **Tidak mengirim order.**

```bash
python cek_koneksi.py
```

---

### Langkah 2 — Saring universe

Membuat / memperbarui `daftar_40.json` dari volume, watchlist, dan filter.

```bash
python penyaring.py
```

Opsional — cek risk & keanggotaan universe:

```bash
python cek_risk_universe.py
```

---

### Langkah 3 — Generate sinyal (strategi Trend Grid Sederhana)

Membaca `daftar_40.json`, menganalisis candle, menulis `signal.json`.

```bash
python signal_engine.py
```

Periksa hasil:

```bash
python -c "import json; s=json.load(open('signal.json')); print('bot_ready:', s.get('bot_ready_count')); print('reject:', s.get('rejection_counts'))"
```

Jika `bot_ready_count` masih 0, longgarkan sedikit di `.env` (mis. `ADX_TREND_MIN=15`, `RANGE_MIN_ATR=2.5`, `SCORE_MIN=35`) lalu ulangi langkah 3.

---

### Langkah 4 — Paper (simulasi lokal, tanpa order exchange)

```bash
python paper.py --status
python paper.py
python paper.py --loop
python scanner.py --sekali
python scanner.py --interval 300
```

---

### Langkah 5 — Preflight Demo (tanpa mengirim order)

Memeriksa fee, spread, depth, net bps, geometri TP/SL.

```bash
python uji_paper_demo.py --once --demo-preflight
```

Pastikan tidak ada penolakan kritis (spread terlalu lebar, depth kurang, net di bawah `DEMO_MIN_NET_BPS`).

---

### Langkah 6 — Uji satu order Demo secara manual

Hanya setelah langkah 1–5 aman. Ganti placeholder dengan angka setup nyata dari `signal.json`:

```bash
python demo_phase7.py BTC LONG ENTRY SL TP NOTIONAL --send
```

Contoh konsep (jangan copy angka sembarangan):

```bash
python demo_phase7.py BTC LONG 95000 94500 96000 20 --send
```

Periksa di Bitget Demo: order ID, fill/partial, fee, TP/SL, cancel bila perlu.

Jika status submit tidak jelas → **hentikan**, rekonsiliasi manual, jangan retry buta.

---

### Langkah 7 — Loop Demo (setelah uji manual lulus)

1. Ubah di `.env`:

```dotenv
DEMO_LOOP_EXECUTION_VERIFIED=on
```

2. Jalankan loop:

```bash
python uji_demo_unified.py --days 14 --interval 300 --send-demo --refresh
```

Tanpa mengirim order:

```bash
python uji_demo_unified.py --once
```

`Ctrl+C` hanya menghentikan proses lokal — order/posisi di exchange bisa tetap aktif.

---

### Langkah 8 — Reset data Demo (opsional)

Hanya jika runner sudah berhenti dan akun Demo bersih:

```bash
python reset_demo_data.py --confirm RESET_DEMO_BERSIH
```

Tool membuat backup di `demo_backups/` sebelum mereset state.

---

## Ringkasan perintah cepat

| Tujuan | Perintah |
|---|---|
| Koneksi | `python cek_koneksi.py` |
| Universe | `python penyaring.py` |
| Sinyal | `python signal_engine.py` |
| Paper sekali | `python paper.py` |
| Scanner | `python scanner.py --interval 300` |
| Preflight Demo | `python uji_paper_demo.py --once --demo-preflight` |
| Order Demo 1 setup | `python demo_phase7.py SYMBOL SIDE ENTRY SL TP NOTIONAL --send` |
| Loop Demo | `python uji_demo_unified.py --days 14 --interval 300 --send-demo` |
| Reset Demo | `python reset_demo_data.py --confirm RESET_DEMO_BERSIH` |

## File arsip

| Lokasi | Isi |
|---|---|
| `docs/phases/` | Dokumentasi fase lama |
| `archive/tests/` | Skrip `tes_*.py` lama |
| `archive/scripts/` | AI selector lama & skrip eksperimen |
| `archive/data_samples/` | Sample JSON / log lama |

File di arsip **tidak dihapus**.

## Peringatan

- Ini eksperimen, bukan nasihat keuangan.
- Paper ≠ eksekusi exchange; Demo ≠ Live.
- Fee, funding, dan slippage dapat menghapus edge yang terlihat di uji singkat.
- Jangan commit file `.env` atau kunci API.
- Jangan aktifkan izin withdraw pada API key.
